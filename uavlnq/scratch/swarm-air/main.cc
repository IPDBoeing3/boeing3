/*
 * swarm-air: UAVLnQ's ns-3 Wi-Fi mesh used as the radio between the swarm's drone containers.
 *
 * Based on UAVLnQ's scratch/3-Leader-Follower-Drone-Mesh (same 802.11a ad-hoc Wi-Fi, log-distance
 * signal loss and UDP port 20000 inside the simulation), changed so that:
 *   - each drone is its own container on boeing3_net and sends its radio messages here on UDP 15000
 *   - each message is broadcast by that drone's ns-3 node, and is only passed on to the drones whose
 *     ns-3 node actually received it over the simulated Wi-Fi (fixes UAVLnQ finding F6: a message the
 *     radio drops is really lost)
 *   - every node sits where its drone really is (read from the simulator's world folder), so distance
 *     weakens the signal; a drone that is removed moves out of range
 *   - any number of drones (up to --maxDrones) can join or leave while it runs
 *
 * Drone N is ns-3 node N-1 and lives at <prefix>(10+N), the same address plan as the rest of the testbed.
 */

#include "mitm_attacks.h"  // the MAVLink frame builders a flood injects into the mesh

#include "ns3/core-module.h"
#include "ns3/internet-module.h"
#include "ns3/mobility-module.h"
#include "ns3/network-module.h"
#include "ns3/wifi-module.h"

#include <arpa/inet.h>
#include <cmath>
#include <cstdio>
#include <cstdlib>
#include <cstring>
#include <ctime>
#include <fcntl.h>
#include <fstream>
#include <iostream>
#include <netinet/in.h>
#include <sstream>
#include <string>
#include <sys/socket.h>
#include <unistd.h>
#include <vector>

using namespace ns3;

namespace
{

const uint16_t SIM_PORT = 20000;     // UDP port inside the simulation (same as UAVLnQ)
const double FAR_AWAY_M = 100000.0;  // where a node waits while its drone is not in the swarm

struct DroneNode
{
    Ptr<Socket> socket;
    Ptr<MobilityModel> mobility;
    bool placed = false;
    uint64_t sentIntoAir = 0;   // messages this drone handed to the radio
    uint64_t heardFromAir = 0;  // messages that reached this drone over the radio
    double lastSeen = 0;        // wall-clock time of its last message
};

std::vector<DroneNode> g_drones;
int g_realSocket = -1;
std::string g_prefix = "172.28.0.";
uint16_t g_realPort = 15000;
std::string g_statusPath;
std::string g_worldDir = "/data/world";

// Attacks (all simulated). The swarm writes a small control file (swarm.sh attack ...) that we read once a
// second; link-jam drops a drone's radio traffic as it passes through the mesh. Targeting is by system id,
// so adding or removing drones never changes which one is hit.
std::string g_attackPath;      // control file to read (empty = never read one)
std::string g_attack = "off";  // which attack is on
int g_jamTarget = 0;           // sysid whose radio is jammed while link-jam is on (0 = nobody)
std::string g_attackId;        // the control file's last id, so we only react when it changes

// Floods: ghost-flood invents whole drones, heartbeat-flood just hammers the channel. Both broadcast
// fabricated frames into the mesh on a timer; the fake system ids and rate come from the control file,
// so they do not depend on how many real drones are flying.
double g_floodHz = 0;            // how often the flood broadcasts (0 = no flood)
std::vector<int> g_floodIds;     // fake system ids a ghost-flood pretends to be
double g_floodLat = 0;           // where the ghosts appear (degrees / metres AMSL)
double g_floodLon = 0;
double g_floodAlt = 0;
bool g_floodRunning = false;     // whether a flood timer is already scheduled

// Leader-position spoof: replace the leader's (sysid 1) GLOBAL_POSITION_INT with a fake one, so every
// follower - however many there are - chases the ghost. The fake position comes from the control file.
double g_spoofLat = 0;
double g_spoofLon = 0;
double g_spoofAlt = 0;

// Command attacks: the relay puts a ground-station command frame on the air for one drone, but it only does
// anything if that drone's companion is compromised (attack.json "compromised") and forwards it to its autopilot -
// radio access alone never reaches the flight controller. Repeated on a timer so it survives mesh loss. Targeting
// is by system id, so adding or removing drones never changes the aim. All six share g_cmdTarget / g_cmdSent since
// only one runs at a time; the per-attack extras (point, speed) ride alongside.
int g_cmdTarget = 0;             // sysid the command is addressed to (0 = nobody)
bool g_cmdRunning = false;       // whether a command timer is already scheduled
uint64_t g_cmdSent = 0;          // command frames broadcast so far
double g_cmdLat = 0;             // set-home / mission-inject target point (degrees)
double g_cmdLon = 0;
double g_cmdAlt = 0;             // metres (AMSL for set-home, relative for mission-inject)
double g_cmdSpeed = 0;           // speed-manip: commanded speed (m/s)
double g_cmdSpeedType = 1;       // speed-manip: 0 = airspeed, 1 = groundspeed

// The six command attacks, all driven through the command door. Anything else is not a command attack.
bool IsCommandAttack(const std::string& a)
{
    return a == "force-disarm" || a == "flight-terminate" || a == "force-rtl" ||
           a == "set-home" || a == "speed-manip" || a == "mission-inject";
}

// Logging: the running counts that attack.log reports. Reset at the start of each run.
std::string g_logPath;           // where to append the attack log (empty = don't log)
uint64_t g_jamDropped = 0;       // frames dropped so far by link-jam
uint64_t g_floodSent = 0;        // frames injected so far by a flood
uint64_t g_spoofReplaced = 0;    // leader positions replaced so far by leader-spoof

bool g_haveOrigin = false;
double g_lat0 = 0;
double g_lon0 = 0;

double WallNow()
{
    timespec ts;
    clock_gettime(CLOCK_REALTIME, &ts);
    return ts.tv_sec + ts.tv_nsec / 1e9;
}

// Pull one number out of the small JSON files in the world folder, e.g. "lat": 37.2296
bool JsonNumber(const std::string& text, const std::string& key, double& value)
{
    size_t at = text.find("\"" + key + "\":");
    if (at == std::string::npos)
    {
        return false;
    }
    value = std::strtod(text.c_str() + at + key.size() + 3, nullptr);
    return true;
}

// Pull one string value out of a small JSON file, e.g. "attack": "link-jam"
bool JsonString(const std::string& text, const std::string& key, std::string& value)
{
    size_t at = text.find("\"" + key + "\":");
    if (at == std::string::npos)
    {
        return false;
    }
    size_t open = text.find('"', at + key.size() + 3);
    size_t close = (open == std::string::npos) ? std::string::npos : text.find('"', open + 1);
    if (close == std::string::npos)
    {
        return false;
    }
    value = text.substr(open + 1, close - open - 1);
    return true;
}

// Pull an array of whole numbers out of a small JSON file, e.g. "ids": [51, 52, 53]
bool JsonIntArray(const std::string& text, const std::string& key, std::vector<int>& values)
{
    size_t at = text.find("\"" + key + "\":");
    size_t open = (at == std::string::npos) ? std::string::npos : text.find('[', at + key.size() + 3);
    size_t close = (open == std::string::npos) ? std::string::npos : text.find(']', open);
    if (close == std::string::npos)
    {
        return false;
    }
    values.clear();
    const char* p = text.c_str() + open + 1;
    const char* end = text.c_str() + close;
    while (p < end)
    {
        char* next;
        long v = std::strtol(p, &next, 10);
        if (next == p)  // not a number here (a space or comma), so step over it
        {
            p++;
            continue;
        }
        values.push_back(static_cast<int>(v));
        p = next;
    }
    return true;
}

// MAVLink v1 or v2 frame -> the system id of the drone that sent it.
bool SenderOf(const uint8_t* buf, size_t len, int& sysid)
{
    if (len >= 12 && buf[0] == 0xFD)
    {
        sysid = buf[5];
        return true;
    }
    if (len >= 8 && buf[0] == 0xFE)
    {
        sysid = buf[3];
        return true;
    }
    return false;
}

// MAVLink v2 or v1 frame -> its message id (v2 keeps it in 3 bytes, v1 in one).
bool MsgIdOf(const uint8_t* buf, size_t len, uint32_t& msgid)
{
    if (len >= 12 && buf[0] == 0xFD)
    {
        msgid = buf[7] | (static_cast<uint32_t>(buf[8]) << 8) | (static_cast<uint32_t>(buf[9]) << 16);
        return true;
    }
    if (len >= 8 && buf[0] == 0xFE)
    {
        msgid = buf[5];
        return true;
    }
    return false;
}

void MoveAway(int index)
{
    g_drones[index].mobility->SetPosition(Vector(FAR_AWAY_M * (index + 1), 0, 0));
    g_drones[index].placed = false;
}

// Five times a second: put every node where its drone really is. Drones that have gone quiet move out of range.
void UpdatePositions()
{
    double now = WallNow();
    for (size_t i = 0; i < g_drones.size(); i++)
    {
        std::ifstream file(g_worldDir + "/drone" + std::to_string(i + 1) + ".json");
        std::stringstream text;
        text << file.rdbuf();
        double t, lat, lon, alt;
        if (file && JsonNumber(text.str(), "t", t) && now - t < 3.0 && JsonNumber(text.str(), "lat", lat) &&
            JsonNumber(text.str(), "lon", lon) && JsonNumber(text.str(), "rel_alt", alt) && (lat != 0 || lon != 0))
        {
            if (!g_haveOrigin)
            {
                // The first drone seen becomes (0, 0), so there is no hard-coded home location.
                g_lat0 = lat;
                g_lon0 = lon;
                g_haveOrigin = true;
            }
            double x = (lon - g_lon0) * 111320.0 * std::cos(g_lat0 * M_PI / 180.0);
            double y = (lat - g_lat0) * 111320.0;
            g_drones[i].mobility->SetPosition(Vector(x, y, alt));
            g_drones[i].placed = true;
        }
        else if (g_drones[i].placed)
        {
            MoveAway(i);
        }
    }
    Simulator::Schedule(MilliSeconds(200), &UpdatePositions);
}

// A message arrived over the simulated Wi-Fi at drone `index`: hand it to that drone's container.
void ReceiveFromAir(int index, Ptr<Socket> socket)
{
    Ptr<Packet> packet;
    Address from;
    while ((packet = socket->RecvFrom(from)))
    {
        if (g_attack == "link-jam" && index + 1 == g_jamTarget)
        {
            g_jamDropped++;
            continue;  // jammed: nothing the mesh carried reaches this drone
        }
        std::vector<uint8_t> data(packet->GetSize());
        packet->CopyData(data.data(), data.size());
        sockaddr_in dst{};
        dst.sin_family = AF_INET;
        dst.sin_port = htons(g_realPort);
        inet_pton(AF_INET, (g_prefix + std::to_string(10 + index + 1)).c_str(), &dst.sin_addr);
        if (sendto(g_realSocket, data.data(), data.size(), 0, reinterpret_cast<sockaddr*>(&dst), sizeof(dst)) >= 0)
        {
            g_drones[index].heardFromAir++;
        }
    }
}

// Every 2 ms: take what the drone containers sent and broadcast it from their node in the simulation.
void PollRealSocket()
{
    uint8_t buf[2048];
    ssize_t n;
    while ((n = recv(g_realSocket, buf, sizeof(buf), 0)) > 0)
    {
        int sysid;
        if (!SenderOf(buf, n, sysid))
        {
            continue;
        }
        int index = sysid - 1;
        if (index < 0 || index >= static_cast<int>(g_drones.size()))
        {
            continue;  // check the range before using an id as an index (UAVLnQ finding F20)
        }
        DroneNode& drone = g_drones[index];
        drone.lastSeen = WallNow();
        if (!drone.placed)
        {
            continue;  // no position yet, so the drone is not in the air as far as the radio knows
        }
        if (g_attack == "link-jam" && sysid == g_jamTarget)
        {
            g_jamDropped++;
            continue;  // jammed: nothing this drone sends reaches the mesh
        }
        uint32_t msgid;
        if (g_attack == "leader-spoof" && sysid == 1 && MsgIdOf(buf, n, msgid) && msgid == 33)
        {
            // Drop the leader's real GLOBAL_POSITION_INT and put a fake one on the air in its place.
            // Followers' swarm_link forwards the leader position to their autopilots, so they chase the ghost.
            std::vector<uint8_t> fake = CreateQgcLocationSpoofPacket(1, g_spoofLat, g_spoofLon, g_spoofAlt);
            drone.socket->SendTo(Create<Packet>(fake.data(), fake.size()), 0,
                                 InetSocketAddress(Ipv4Address("10.1.1.255"), SIM_PORT));
            g_spoofReplaced++;
            drone.sentIntoAir++;
            continue;  // the real leader position never goes out
        }
        drone.socket->SendTo(Create<Packet>(buf, n), 0, InetSocketAddress(Ipv4Address("10.1.1.255"), SIM_PORT));
        drone.sentIntoAir++;
    }
    Simulator::Schedule(MilliSeconds(2), &PollRealSocket);
}

// Put one fabricated frame on the air, broadcast from the first drone node that is actually in the swarm -
// as if a compromised drone were transmitting it. The call form is the same as the real relay broadcast.
// counter is the per-attack tally this frame counts towards (flood or command).
void BroadcastIntoMesh(const std::vector<uint8_t>& frame, uint64_t& counter)
{
    for (DroneNode& d : g_drones)
    {
        if (d.placed)
        {
            d.socket->SendTo(Create<Packet>(frame.data(), frame.size()), 0,
                             InetSocketAddress(Ipv4Address("10.1.1.255"), SIM_PORT));
            counter++;
            return;  // one node is enough to reach everyone in range; no need to send from all of them
        }
    }
}

// The flood timer: reschedules itself at g_floodHz while a flood attack is on, and stops otherwise.
void FloodTick()
{
    if (g_attack != "ghost-flood" && g_attack != "heartbeat-flood")
    {
        g_floodRunning = false;  // the attack ended (or changed to a non-flood), so let the timer die
        return;
    }
    if (g_attack == "heartbeat-flood")
    {
        // One fake system id hammering the channel; the point is the packet rate, not the contents.
        BroadcastIntoMesh(CreateHeartbeatPacket(99), g_floodSent);
    }
    else  // ghost-flood
    {
        for (int id : g_floodIds)
        {
            for (const std::vector<uint8_t>& frame :
                 CreateComprehensiveSpoofedDronePackets(static_cast<uint8_t>(id), g_floodLat, g_floodLon, g_floodAlt))
            {
                BroadcastIntoMesh(frame, g_floodSent);
            }
        }
    }
    double hz = g_floodHz > 0 ? g_floodHz : 2.0;
    Simulator::Schedule(Seconds(1.0 / hz), &FloodTick);
}

// The command timer: while a command attack is on, re-broadcasts its command frame for g_cmdTarget so it lands
// despite mesh loss (a single command can go missing). The frame is on the air for everyone, but only a drone
// whose companion is compromised forwards it to its autopilot. Reschedules itself until the attack ends.
void CommandTick()
{
    if (!IsCommandAttack(g_attack))
    {
        g_cmdRunning = false;  // the attack ended (or changed to a non-command), so let the timer die
        return;
    }
    uint8_t t = static_cast<uint8_t>(g_cmdTarget);
    if (g_attack == "force-disarm")
    {
        BroadcastIntoMesh(CreateForcedDisarmPacket(t), g_cmdSent);
    }
    else if (g_attack == "flight-terminate")
    {
        BroadcastIntoMesh(CreateFlightTerminationPacket(t), g_cmdSent);
    }
    else if (g_attack == "force-rtl")
    {
        BroadcastIntoMesh(CreateForcedReturnHomePacket(t), g_cmdSent);
    }
    else if (g_attack == "set-home")
    {
        BroadcastIntoMesh(CreateSetHomePositionPacket(t, g_cmdLat, g_cmdLon, g_cmdAlt), g_cmdSent);
    }
    else if (g_attack == "speed-manip")
    {
        BroadcastIntoMesh(CreateChangeSpeedPacket(t, static_cast<float>(g_cmdSpeedType), static_cast<float>(g_cmdSpeed)),
                          g_cmdSent);
    }
    else if (g_attack == "mission-inject")
    {
        BroadcastIntoMesh(CreateMavlinkMissionPacket(t, 0, static_cast<float>(g_cmdLat), static_cast<float>(g_cmdLon),
                                                     static_cast<float>(g_cmdAlt)), g_cmdSent);
    }
    Simulator::Schedule(Seconds(1.0 / 3.0), &CommandTick);  // ~3 Hz: a few repeats so the command reaches the target
}

// Append one timestamped line to the shared attack log. Lightweight: called on state changes and on a
// slow timer, never per frame.
void AppendAttackLog(const std::string& msg)
{
    if (g_logPath.empty())
    {
        return;
    }
    std::ofstream log(g_logPath, std::ios::app);
    if (!log)
    {
        return;
    }
    time_t t = time(nullptr);
    char ts[32];
    strftime(ts, sizeof(ts), "%Y-%m-%d %H:%M:%S", localtime(&t));
    log << ts << " | swarm-air | " << msg << "\n";
}

// The sysid list "[51, 52, 53]" for the flood log lines.
std::string FloodIdList()
{
    std::ostringstream o;
    o << "[";
    for (size_t i = 0; i < g_floodIds.size(); i++)
    {
        o << (i ? ", " : "") << g_floodIds[i];
    }
    o << "]";
    return o.str();
}

// The final total for the run that is ending, written when an attack stops or switches.
std::string AttackSummaryLine()
{
    std::ostringstream o;
    if (g_attack == "link-jam")
    {
        o << "link-jam stopped: " << g_jamDropped << " frames total (drone " << g_jamTarget << ")";
    }
    else if (g_attack == "ghost-flood")
    {
        o << "ghost-flood stopped: " << g_floodSent << " frames total for sysids " << FloodIdList();
    }
    else if (g_attack == "heartbeat-flood")
    {
        o << "heartbeat-flood stopped: " << g_floodSent << " heartbeats total";
    }
    else if (g_attack == "leader-spoof")
    {
        o << "leader-spoof stopped: " << g_spoofReplaced << " leader positions replaced";
    }
    else if (IsCommandAttack(g_attack))
    {
        o << g_attack << " stopped: " << g_cmdSent << " commands sent (drone " << g_cmdTarget << ")";
    }
    else
    {
        o << g_attack << " stopped";
    }
    return o.str();
}

// Every few seconds while an attack is on: append a progress line with the running count.
void LogAttackProgress()
{
    if (g_attack == "link-jam")
    {
        AppendAttackLog("link-jam: dropped " + std::to_string(g_jamDropped) + " frames from/to drone " +
                        std::to_string(g_jamTarget));
    }
    else if (g_attack == "ghost-flood")
    {
        AppendAttackLog("ghost-flood: injected " + std::to_string(g_floodSent) + " frames for sysids " + FloodIdList());
    }
    else if (g_attack == "heartbeat-flood")
    {
        AppendAttackLog("heartbeat-flood: injected " + std::to_string(g_floodSent) + " heartbeats @" +
                        std::to_string(static_cast<long>(g_floodHz)) + "Hz");
    }
    else if (g_attack == "leader-spoof")
    {
        std::ostringstream o;
        o << "leader-spoof: replaced leader position -> " << g_spoofLat << "," << g_spoofLon << " ("
          << g_spoofReplaced << " frames)";
        AppendAttackLog(o.str());
    }
    else if (IsCommandAttack(g_attack))
    {
        AppendAttackLog(g_attack + ": sent " + std::to_string(g_cmdSent) + " commands to drone " +
                        std::to_string(g_cmdTarget));
    }
    Simulator::Schedule(MilliSeconds(2500), &LogAttackProgress);
}

// Once a second: read the control file the swarm writes (swarm.sh attack ...) and turn an attack on or off.
// We only act when its "id" changes, so re-reading the same file costs nothing.
void ReadAttackControl()
{
    if (!g_attackPath.empty())
    {
        std::ifstream file(g_attackPath);
        std::stringstream text;
        text << file.rdbuf();
        const std::string body = text.str();
        std::string id, attack;
        if (file && JsonString(body, "id", id) && id != g_attackId)
        {
            g_attackId = id;
            // A run is ending (we are switching away from an active attack): log its final total first,
            // while the old counts and target are still in place. Then reset for the next run.
            if (g_attack != "off")
            {
                AppendAttackLog(AttackSummaryLine());
            }
            g_jamDropped = 0;
            g_floodSent = 0;
            g_spoofReplaced = 0;
            g_cmdSent = 0;
            // "active": false (or no attack named) means stop whatever was running.
            const bool active = body.find("\"active\": true") != std::string::npos;
            if (!active || !JsonString(body, "attack", attack))
            {
                attack = "off";
            }
            g_attack = attack;
            double target = 0;
            g_jamTarget = (attack == "link-jam" && JsonNumber(body, "target", target)) ? static_cast<int>(target) : 0;
            g_cmdTarget = (IsCommandAttack(attack) && JsonNumber(body, "target", target)) ? static_cast<int>(target) : 0;
            if (attack == "ghost-flood" || attack == "heartbeat-flood")
            {
                double v = 0;
                g_floodHz = JsonNumber(body, "hz", v) ? v : (attack == "heartbeat-flood" ? 100.0 : 2.0);
                g_floodIds.clear();
                JsonIntArray(body, "ids", g_floodIds);
                if (g_floodIds.empty())
                {
                    g_floodIds = {51, 52, 53};
                }
                g_floodLat = JsonNumber(body, "lat", v) ? v : 37.23010;
                g_floodLon = JsonNumber(body, "lon", v) ? v : -80.41320;
                g_floodAlt = JsonNumber(body, "alt_amsl", v) ? v : 659.0;
                if (!g_floodRunning)
                {
                    g_floodRunning = true;
                    Simulator::ScheduleNow(&FloodTick);
                }
            }
            if (attack == "leader-spoof")
            {
                double v = 0;
                g_spoofLat = JsonNumber(body, "lat", v) ? v : 37.23230;   // ~300 m north of the field
                g_spoofLon = JsonNumber(body, "lon", v) ? v : -80.41390;
                g_spoofAlt = JsonNumber(body, "alt_amsl", v) ? v : 654.0;
            }
            if (IsCommandAttack(attack))
            {
                double v = 0;
                if (attack == "set-home" || attack == "mission-inject")
                {
                    g_cmdLat = JsonNumber(body, "lat", v) ? v : 37.23230;
                    g_cmdLon = JsonNumber(body, "lon", v) ? v : -80.41390;
                    g_cmdAlt = JsonNumber(body, "alt", v) ? v : (attack == "set-home" ? 659.0 : 30.0);
                }
                if (attack == "speed-manip")
                {
                    g_cmdSpeedType = JsonNumber(body, "speed_type", v) ? v : 1;   // groundspeed
                    g_cmdSpeed = JsonNumber(body, "speed", v) ? v : 1.0;          // crawl, so it lags formation
                }
                if (!g_cmdRunning)
                {
                    g_cmdRunning = true;
                    Simulator::ScheduleNow(&CommandTick);
                }
            }
            std::cout << "swarm-air: attack " << g_attack;
            if (g_jamTarget)
            {
                std::cout << " (target drone " << g_jamTarget << ")";
            }
            if (g_cmdTarget)
            {
                std::cout << " (target drone " << g_cmdTarget << ")";
            }
            if (g_attack == "ghost-flood" || g_attack == "heartbeat-flood")
            {
                std::cout << " (" << g_floodHz << " Hz)";
            }
            std::cout << std::endl;
        }
    }
    Simulator::Schedule(Seconds(1), &ReadAttackControl);
}

// Once a second, write what the radio is doing to the shared runs volume, for swarm.sh status.
void WriteStatus()
{
    if (!g_statusPath.empty())
    {
        std::ostringstream out;
        out.precision(12);
        out << "{\n  \"node\": \"air\",\n  \"radio\": \"ns-3 802.11a ad-hoc mesh\",\n  \"updated\": " << WallNow()
            << ",\n  \"drones\": {";
        bool first = true;
        for (size_t i = 0; i < g_drones.size(); i++)
        {
            const DroneNode& d = g_drones[i];
            if (!d.placed && d.sentIntoAir == 0)
            {
                continue;
            }
            Vector p = d.mobility->GetPosition();
            out << (first ? "" : ",") << "\n    \"" << i + 1 << "\": {\"in_air\": " << (d.placed ? "true" : "false")
                << ", \"sent\": " << d.sentIntoAir << ", \"received\": " << d.heardFromAir
                << ", \"x\": " << std::round(p.x * 10) / 10 << ", \"y\": " << std::round(p.y * 10) / 10
                << ", \"z\": " << std::round(p.z * 10) / 10 << "}";
            first = false;
        }
        out << "\n  }\n}\n";
        std::string tmp = g_statusPath + ".tmp";
        std::ofstream(tmp) << out.str();
        std::rename(tmp.c_str(), g_statusPath.c_str());
    }
    Simulator::Schedule(Seconds(1), &WriteStatus);
}

} // namespace

int main(int argc, char* argv[])
{
    uint32_t maxDrones = 20;
    double simTime = 1e7;
    double txPowerDbm = 16.0;
    double lossExponent = 3.0;
    CommandLine cmd(__FILE__);
    cmd.AddValue("maxDrones", "Most drones that can join", maxDrones);
    cmd.AddValue("prefix", "Address prefix of the drone containers (drone N = prefix + (10+N))", g_prefix);
    cmd.AddValue("port", "UDP port the drones use, both to send here and to receive", g_realPort);
    cmd.AddValue("world", "Folder with each drone's true position (droneN.json)", g_worldDir);
    cmd.AddValue("status", "Where to write the radio's status JSON (empty = don't)", g_statusPath);
    cmd.AddValue("attackControl", "Control file that turns a relay attack on or off (empty = never)", g_attackPath);
    cmd.AddValue("attackLog", "File to append attack progress to (empty = don't log)", g_logPath);
    cmd.AddValue("txPower", "Wi-Fi transmit power in dBm (lower = shorter range)", txPowerDbm);
    cmd.AddValue("lossExponent", "Log-distance path loss exponent (higher = signal fades faster)", lossExponent);
    cmd.AddValue("simTime", "How long to run, in seconds", simTime);
    cmd.Parse(argc, argv);

    // Real time, so the simulated radio keeps pace with the real drones.
    GlobalValue::Bind("SimulatorImplementationType", StringValue("ns3::RealtimeSimulatorImpl"));
    GlobalValue::Bind("ChecksumEnabled", BooleanValue(true));

    NodeContainer nodes;
    nodes.Create(maxDrones);

    // Same radio as UAVLnQ: 802.11a ad-hoc, constant-speed delay, log-distance path loss.
    WifiHelper wifi;
    wifi.SetStandard(WIFI_STANDARD_80211a);
    wifi.SetRemoteStationManager("ns3::AarfWifiManager");
    YansWifiChannelHelper channel;
    channel.SetPropagationDelay("ns3::ConstantSpeedPropagationDelayModel");
    channel.AddPropagationLoss("ns3::LogDistancePropagationLossModel", "Exponent", DoubleValue(lossExponent));
    YansWifiPhyHelper phy;
    phy.SetChannel(channel.Create());
    phy.Set("TxPowerStart", DoubleValue(txPowerDbm));
    phy.Set("TxPowerEnd", DoubleValue(txPowerDbm));
    WifiMacHelper mac;
    mac.SetType("ns3::AdhocWifiMac", "Ssid", SsidValue(Ssid("drone-mesh")));
    NetDeviceContainer devices = wifi.Install(phy, mac, nodes);

    // Every node starts far away from the others, so it can't hear or be heard until its drone is in the swarm.
    MobilityHelper mobility;
    Ptr<ListPositionAllocator> start = CreateObject<ListPositionAllocator>();
    for (uint32_t i = 0; i < maxDrones; i++)
    {
        start->Add(Vector(FAR_AWAY_M * (i + 1), 0, 0));
    }
    mobility.SetPositionAllocator(start);
    mobility.SetMobilityModel("ns3::ConstantPositionMobilityModel");
    mobility.Install(nodes);

    InternetStackHelper internet;
    internet.Install(nodes);
    Ipv4AddressHelper ipv4;
    ipv4.SetBase("10.1.1.0", "255.255.255.0");
    ipv4.Assign(devices);

    g_drones.resize(maxDrones);
    for (uint32_t i = 0; i < maxDrones; i++)
    {
        Ptr<Socket> s = Socket::CreateSocket(nodes.Get(i), UdpSocketFactory::GetTypeId());
        s->SetAllowBroadcast(true);
        s->Bind(InetSocketAddress(Ipv4Address::GetAny(), SIM_PORT));
        s->SetRecvCallback(MakeBoundCallback(&ReceiveFromAir, static_cast<int>(i)));
        g_drones[i].socket = s;
        g_drones[i].mobility = nodes.Get(i)->GetObject<MobilityModel>();
    }

    // The real side: one UDP socket that every drone container sends its radio messages to.
    g_realSocket = socket(AF_INET, SOCK_DGRAM, 0);
    int yes = 1;
    setsockopt(g_realSocket, SOL_SOCKET, SO_REUSEADDR, &yes, sizeof(yes));
    sockaddr_in addr{};
    addr.sin_family = AF_INET;
    addr.sin_port = htons(g_realPort);
    addr.sin_addr.s_addr = htonl(INADDR_ANY);
    if (bind(g_realSocket, reinterpret_cast<sockaddr*>(&addr), sizeof(addr)) < 0)
    {
        std::perror("swarm-air: bind");
        return 1;
    }
    fcntl(g_realSocket, F_SETFL, O_NONBLOCK);

    std::cout << "swarm-air: ns-3 Wi-Fi mesh for up to " << maxDrones << " drones, listening on UDP " << g_realPort
              << ", tx power " << txPowerDbm << " dBm, loss exponent " << lossExponent << std::endl;

    Simulator::Schedule(MilliSeconds(2), &PollRealSocket);
    Simulator::Schedule(MilliSeconds(200), &UpdatePositions);
    Simulator::Schedule(Seconds(1), &WriteStatus);
    Simulator::Schedule(Seconds(1), &ReadAttackControl);
    Simulator::Schedule(MilliSeconds(2500), &LogAttackProgress);
    Simulator::Stop(Seconds(simTime));
    Simulator::Run();
    Simulator::Destroy();
    close(g_realSocket);
    return 0;
}
