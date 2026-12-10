// Only ReceiveFromAir may forward a modeled radio packet to a container.
#include "ns3/core-module.h"
#include "ns3/internet-module.h"
#include "ns3/mobility-module.h"
#include "ns3/network-module.h"
#include "ns3/wifi-module.h"
#include <arpa/inet.h>
#include <fcntl.h>
#include <sys/socket.h>
#include <unistd.h>
#include <cmath>
#include <ctime>
#include <fstream>
#include <iostream>
#include <sstream>
#include "radio.h"
using namespace ns3;
namespace {
constexpr uint16_t SIM_PORT = 20000;
constexpr double FAR = 100000.;
struct Drone {
    Ptr<Socket> socket;
    Ptr<MobilityModel> mobility;
    bool placed = false;
    uint64_t sent = 0, received = 0;
};
std::vector<Drone> drones;
Ptr<Socket> attacker;
Ipv4InterfaceContainer addresses;
int realSocket = -1;
std::string prefix="172.28.0.", world="/data/world", status="/data/network/air.json";
std::string runId, epoch, experiment, evidenceRoot="/data/network/radio";
std::string bindAddress="0.0.0.0", missionPath="/data/network/mission.json";
std::string attackName="none", attackState="none";
std::vector<uint32_t> attackTargets;
uint16_t realPort=15000;
uint64_t txCounter=0, deliveryCounter=0, bridgeDrops=0, rejected=0, simulatedDrops=0;
std::set<int> blocked;
std::map<uint64_t, Json> pending;
std::ofstream evidence;
bool origin=false, invalid=false, closed=false, formation=false, cancelled=false, quiesced=false;
double lat0=0, lon0=0, started=0, formationAt=0, at=50, maxLag=0;
EventId attackEvent;
double Clock(clockid_t id) { timespec t; clock_gettime(id,&t); return t.tv_sec+t.tv_nsec/1e9; }
double WallNow() { return Clock(CLOCK_REALTIME); }
Json Base(const std::string& event) {
    return {{"event",event},{"run",runId},{"epoch",epoch},{"sim_time",Simulator::Now().GetSeconds()},
            {"wall_time",WallNow()},{"monotonic_time",Clock(CLOCK_MONOTONIC)}};
}
void Record(Json j) {
    evidence << j.dump() << '\n';
    if (!evidence) { invalid=true; closed=true; Simulator::Stop(); }
}
Json PacketEvent(const std::string& event,const Provenance& p,uint32_t receiver,const std::vector<uint8_t>& bytes,uint64_t delivery=0) {
    auto j=Base(event);
    j.update({{"tx",p.tx},{"sender",p.sender},{"receiver",receiver},{"delivery",delivery},{"payload",Hex(bytes)}});
    return j;
}
void Transmit(Ptr<Socket> socket,uint32_t sender,uint32_t receiver,uint16_t port,const std::vector<uint8_t>& bytes) {
    if (closed||invalid||quiesced) return;
    Provenance p; p.tx=++txCounter; p.sender=sender;
    auto packet=Create<Packet>(bytes.data(),bytes.size()); packet->AddPacketTag(p);
    auto j=PacketEvent("submitted",p,receiver,bytes); j["port"]=port; Record(j);
    if(pending.size()>=65536){invalid=true;return;}
    pending[p.tx]=j;
    Simulator::Schedule(Seconds(30),+[](uint64_t id){pending.erase(id);},p.tx);
    auto dest=receiver ? addresses.GetAddress(receiver-1) : Ipv4Address("10.1.1.255");
    int result=socket->SendTo(packet,0,InetSocketAddress(dest,port));
    Record(PacketEvent(result>=0 ? "socket_accepted" : "send_failed",p,receiver,bytes));
}
void PhysicalTransmit(Ptr<const Packet> packet,double /* watts */) {
    Provenance p;
    if(!packet->PeekPacketTag(p))return; // ARP and other radio control traffic
    auto found=pending.find(p.tx);
    if(found==pending.end()){invalid=true;return;}
    auto j=found->second;
    j["event"]="transmitted";j["sim_time"]=Simulator::Now().GetSeconds();j["wall_time"]=WallNow();
    j["monotonic_time"]=Clock(CLOCK_MONOTONIC);Record(j);
}
void UpdatePositions() {
    for (size_t i=0;i<drones.size();++i) {
        auto& d=drones[i];
        try {
            auto j=ReadJson(world+"/drone"+std::to_string(i+1)+".json");
            double lat=j.at("lat"),lon=j.at("lon"),alt=j.at("rel_alt");
            if (WallNow()-j.at("t").get<double>()>3||(!lat&&!lon)) throw std::runtime_error("stale");
            if (!origin&&i==0) {lat0=lat;lon0=lon;origin=true;}
            if (!origin) continue;
            d.mobility->SetPosition(Vector((lon-lon0)*111320*std::cos(lat0*M_PI/180),(lat-lat0)*111320,alt)); d.placed=true;
        } catch (const std::exception&) {d.mobility->SetPosition(Vector(FAR*(i+1),0,0));d.placed=false;}
    }
    Simulator::Schedule(MilliSeconds(200),&UpdatePositions);
}
void ReceiveFromAir(uint32_t receiver,Ptr<Socket> socket) {
    Ptr<Packet> packet;
    for (int batch=0;batch<128&&(packet=socket->Recv());++batch) {
        if (closed||invalid) continue;
        Provenance p;
        if (!packet->PeekPacketTag(p)) {invalid=true;continue;}
        std::vector<uint8_t> bytes(packet->GetSize()); packet->CopyData(bytes.data(),bytes.size());
        if (quiesced) {Record(PacketEvent("shutdown_discard",p,receiver,bytes));continue;}
        // Test-only application-reception loss inside ns-3, distinct from PHY loss.
        if (p.sender==0&&blocked.count(receiver)) {
            ++simulatedDrops;Record(PacketEvent("simulated_drop",p,receiver,bytes));continue;
        }
        if (!drones[receiver-1].placed) continue;
        auto id=++deliveryCounter;
        auto j=PacketEvent("ns3_receive",p,receiver,bytes,id);Record(j);
        j["v"]=2;j["event"]="delivery";auto encoded=j.dump();
        sockaddr_in dest{};dest.sin_family=AF_INET;dest.sin_port=htons(realPort);
        inet_pton(AF_INET,(prefix+std::to_string(10+receiver)).c_str(),&dest.sin_addr);
        int n=sendto(realSocket,encoded.data(),encoded.size(),0,reinterpret_cast<sockaddr*>(&dest),sizeof(dest));
        if (n==static_cast<int>(encoded.size())) {
            ++drones[receiver-1].received;Record(PacketEvent("bridge_sent",p,receiver,bytes,id));
        } else {++bridgeDrops;Record(PacketEvent("bridge_drop",p,receiver,bytes,id));}
    }
    if (socket->GetRxAvailable()) Simulator::Schedule(MilliSeconds(1),&ReceiveFromAir,receiver,socket);
}
void PollRealSocket() {
    char buffer[4097];sockaddr_in source{};socklen_t length=sizeof(source);
    for (int batch=0;batch<128;++batch) {
        ssize_t n=recvfrom(realSocket,buffer,sizeof(buffer),0,reinterpret_cast<sockaddr*>(&source),&length);
        if (n<0) break;
        try {
            if (closed||invalid||quiesced||n>4096||ntohs(source.sin_port)!=realPort) throw std::runtime_error("endpoint");
            auto j=Json::parse(buffer,buffer+n);auto sender=j.at("sender").get<uint32_t>();
            if (sender<1||sender>drones.size()) throw std::runtime_error("node");
            in_addr expected{};inet_pton(AF_INET,(prefix+std::to_string(10+sender)).c_str(),&expected);
            if (source.sin_addr.s_addr!=expected.s_addr||j.at("v")!=2||j.at("run")!=runId||j.at("epoch")!=epoch||j.at("event")!="uplink")
                throw std::runtime_error("identity");
            auto bytes=Unhex(j.at("payload").get<std::string>());
            if (!drones[sender-1].placed) continue;
            Transmit(drones[sender-1].socket,sender,0,SIM_PORT,bytes);++drones[sender-1].sent;
        } catch (const std::exception&) {++rejected;}
    }
    Simulator::Schedule(MilliSeconds(2),&PollRealSocket);
}
void EmitAttack() {
    if (cancelled||closed||invalid) return;
    attackState="emitting";
    auto emissions=attackName=="ForceRTL" ? swarm_attacks::ForceRTL(attackTargets) : swarm_attacks::HeartbeatFlood(drones.size());
    for (const auto& e:emissions) Transmit(attacker,0,e.receiver,e.port,e.bytes);
    double cutoff=attackName=="ForceRTL" ? swarm_attacks::RTL_CUTOFF : swarm_attacks::FLOOD_CUTOFF;
    double interval=attackName=="ForceRTL" ? swarm_attacks::RTL_INTERVAL : swarm_attacks::FLOOD_INTERVAL;
    // Same legacy boundary: an emission before cutoff schedules one more interval.
    if (Simulator::Now().GetSeconds()-formationAt<cutoff) attackEvent=Simulator::Schedule(Seconds(interval),&EmitAttack);
    else {attackState="finished";Record(Base("attack_finished"));}
}
void CancelAttack() {
    if (cancelled) return;
    cancelled=true;attackEvent.Cancel();
    if (attackState=="scheduled"||attackState=="waiting") attackState="skipped";
    else if (attackState=="emitting") attackState="cancelled";
    auto j=Base("attack_cancelled");j["state"]=attackState;Record(j);
}
void Control() {
    try {
        if (!experiment.empty()) {
            auto j=ReadJson(experiment);
            if (j.at("run")!=runId) throw std::runtime_error("experiment changed");
            auto phase=j.at("phase").get<std::string>();
            if (phase=="formation"&&!formation&&!cancelled) {
                formation=true;formationAt=Simulator::Now().GetSeconds();Record(Base("formation_ack"));
                if (attackName!="none") {
                    attackState="scheduled";auto event=Base("attack_scheduled");event["at"]=at;
                    if(attackName=="ForceRTL")event["targets"]=attackTargets;
                    Record(event);
                    attackEvent=Simulator::Schedule(Seconds(at),&EmitAttack);
                }
            }
            auto mission=ReadJson(missionPath);
            if (phase=="cancel"||phase=="quiesce"||phase=="closed"||(formation&&!mission.value("active",false))) CancelAttack();
            // End the radio experiment before closing the Docker-side receive window.
            // Containers acknowledge all already-sent envelopes before phase=closed.
            if (phase=="quiesce"&&!quiesced) {quiesced=true;Record(Base("quiesced"));}
            if (phase=="closed") closed=true;
        }
        double lag=std::max(0.,Clock(CLOCK_MONOTONIC)-started-Simulator::Now().GetSeconds());maxLag=std::max(maxLag,lag);
        if (lag>2) {invalid=true;CancelAttack();}
        evidence.flush();if (!evidence) throw std::runtime_error("evidence write failed");
    } catch (const std::exception& e) {std::cerr<<e.what()<<std::endl;invalid=true;CancelAttack();}
    if (closed) {Record(Base("closed"));Simulator::Stop();return;}
    Simulator::Schedule(MilliSeconds(100),&Control);
}
void WriteStatus() {
    Json j={{"node","air"},{"radio","ns-3 802.11a ad-hoc mesh"},{"protocol",2},{"run",runId},{"epoch",epoch},
        {"updated",WallNow()},{"monotonic_updated",Clock(CLOCK_MONOTONIC)},
        {"invalid",invalid},{"closed",closed},{"quiesced",quiesced},{"formation_ack",formation},{"formation_sim_time",formationAt},
        {"attack",attackName},{"attack_state",attackState},{"attack_targets",attackTargets},{"bridge_drops",bridgeDrops},{"rejected",rejected},
        {"simulated_drops",simulatedDrops},{"max_lag_s",maxLag},{"drones",Json::object()}};
    for (size_t i=0;i<drones.size();++i) {
        const auto& d=drones[i];auto p=d.mobility->GetPosition();
        if (d.placed||d.sent||d.received) j["drones"][std::to_string(i+1)]={{"in_air",d.placed},{"sent",d.sent},{"received",d.received},{"x",p.x},{"y",p.y},{"z",p.z}};
    }
    try {AtomicJson(status,j);}catch(const std::exception& e){std::cerr<<e.what();invalid=true;Simulator::Stop();}
    if (!closed) Simulator::Schedule(Seconds(1),&WriteStatus);
}
}
int main(int argc,char** argv) {
    uint32_t maxDrones=20;double simTime=1e7,txPower=16,exponent=3;
    std::string dropReceivers;bool protocolVersion=false;
    CommandLine cmd(__FILE__);
    cmd.AddValue("protocolVersion","Print protocol version and exit",protocolVersion);
    cmd.AddValue("maxDrones","Drone count/capacity",maxDrones);
    cmd.AddValue("prefix","Container address prefix",prefix);
    cmd.AddValue("port","Docker UDP bridge port",realPort);
    cmd.AddValue("world","Reported SITL positions",world);
    cmd.AddValue("status","Radio status path",status);
    cmd.AddValue("runId","Experiment identity (fresh when omitted)",runId);
    cmd.AddValue("experiment","Managed experiment JSON control file",experiment);
    cmd.AddValue("mission","Mission state file",missionPath);
    cmd.AddValue("bindAddress","Docker bridge bind address",bindAddress);
    cmd.AddValue("evidence","Evidence directory",evidenceRoot);
    cmd.AddValue("testDropAttackReceivers","Test-only ns-3 receive-loss hook: comma-separated IDs",dropReceivers);
    cmd.AddValue("txPower","Transmit power dBm",txPower);
    cmd.AddValue("lossExponent","Path loss exponent",exponent);
    cmd.AddValue("simTime","Maximum simulation time",simTime);cmd.Parse(argc,argv);
    if (protocolVersion){std::cout<<"swarm-air protocol 2 quiesce 1 target_selection 1"<<std::endl;return 0;}
    try {
        if(maxDrones<1||maxDrones>20)throw std::runtime_error("maxDrones must be 1..20");
        if(runId.empty())runId=NewId();
        if(runId.size()>64||runId.find_first_not_of("abcdefghijklmnopqrstuvwxyzABCDEFGHIJKLMNOPQRSTUVWXYZ0123456789-_")!=std::string::npos)throw std::runtime_error("invalid run ID");
        epoch=NewId();Vector attackPosition(0,0,0);
        if(!experiment.empty()){
            auto j=ReadJson(experiment);if(j.at("run")!=runId)throw std::runtime_error("wrong experiment");
            attackName=j.at("attack");at=j.at("at");
            attackPosition=Vector(j.at("position").at(0),j.at("position").at(1),j.at("position").at(2));
            if(attackName!="none"&&attackName!="ForceRTL"&&attackName!="HeartbeatFlood")throw std::runtime_error("unsupported attack");
            if(!std::isfinite(at)||at<0||(attackName=="ForceRTL"&&at>=100)||(attackName=="HeartbeatFlood"&&at>=180))throw std::runtime_error("invalid attack timing");
            if(attackName=="ForceRTL"){
                if(!j.contains("targets")||!j["targets"].is_array()||j["targets"].empty())throw std::runtime_error("ForceRTL requires nonempty targets");
                std::set<uint32_t> seen;
                for(const auto& target:j["targets"]){
                    if(!target.is_number_integer()||target<1||target>maxDrones)throw std::runtime_error("target must be an integer within 1..maxDrones");
                    auto id=target.get<uint32_t>();
                    if(!seen.insert(id).second)throw std::runtime_error("duplicate target");
                    attackTargets.push_back(id);
                }
            }else if(j.contains("targets"))throw std::runtime_error("targets are supported only with ForceRTL");
            attackState=attackName=="none"?"none":"waiting";
        }
        std::stringstream drops(dropReceivers);std::string item;
        while(std::getline(drops,item,','))blocked.insert(std::stoi(item));
        std::filesystem::create_directories(evidenceRoot+"/"+runId);
        evidence.open(evidenceRoot+"/"+runId+"/air-"+epoch+".jsonl");if(!evidence)throw std::runtime_error("cannot open evidence");
        GlobalValue::Bind("SimulatorImplementationType",StringValue("ns3::RealtimeSimulatorImpl"));
        GlobalValue::Bind("ChecksumEnabled",BooleanValue(true));
        NodeContainer nodes;nodes.Create(maxDrones+1);
        WifiHelper wifi;wifi.SetStandard(WIFI_STANDARD_80211a);wifi.SetRemoteStationManager("ns3::AarfWifiManager");
        YansWifiChannelHelper channel;channel.SetPropagationDelay("ns3::ConstantSpeedPropagationDelayModel");
        channel.AddPropagationLoss("ns3::LogDistancePropagationLossModel","Exponent",DoubleValue(exponent));
        YansWifiPhyHelper phy;phy.SetChannel(channel.Create());phy.Set("TxPowerStart",DoubleValue(txPower));phy.Set("TxPowerEnd",DoubleValue(txPower));
        WifiMacHelper mac;mac.SetType("ns3::AdhocWifiMac","Ssid",SsidValue(Ssid("drone-mesh")));
        auto devices=wifi.Install(phy,mac,nodes);
        for(uint32_t i=0;i<devices.GetN();++i)
            DynamicCast<WifiNetDevice>(devices.Get(i))->GetPhy()->TraceConnectWithoutContext("PhyTxBegin",MakeCallback(&PhysicalTransmit));
        MobilityHelper mobility;auto positions=CreateObject<ListPositionAllocator>();
        for(uint32_t i=0;i<maxDrones;++i) { positions->Add(Vector(FAR*(i+1),0,0)); }
        positions->Add(attackPosition);
        mobility.SetPositionAllocator(positions);mobility.SetMobilityModel("ns3::ConstantPositionMobilityModel");mobility.Install(nodes);
        InternetStackHelper internet;internet.Install(nodes);
        Ipv4AddressHelper ipv4;ipv4.SetBase("10.1.1.0","255.255.255.0");addresses=ipv4.Assign(devices);
        drones.resize(maxDrones);
        for(uint32_t i=0;i<maxDrones;++i){
            for(uint16_t port:{SIM_PORT,static_cast<uint16_t>(5550+i)}){
                auto s=Socket::CreateSocket(nodes.Get(i),UdpSocketFactory::GetTypeId());
                s->SetAttribute("RcvBufSize",UintegerValue(1<<20));s->SetAllowBroadcast(true);
                if(s->Bind(InetSocketAddress(Ipv4Address::GetAny(),port)))throw std::runtime_error("sim bind");
                s->SetRecvCallback(MakeBoundCallback(&ReceiveFromAir,i+1));if(port==SIM_PORT)drones[i].socket=s;
            }
            drones[i].mobility=nodes.Get(i)->GetObject<MobilityModel>();
        }
        attacker=Socket::CreateSocket(nodes.Get(maxDrones),UdpSocketFactory::GetTypeId());attacker->Bind();
        realSocket=socket(AF_INET,SOCK_DGRAM,0);int size=1<<20;setsockopt(realSocket,SOL_SOCKET,SO_RCVBUF,&size,sizeof(size));
        sockaddr_in addr{};addr.sin_family=AF_INET;addr.sin_port=htons(realPort);
        if(inet_pton(AF_INET,bindAddress.c_str(),&addr.sin_addr)!=1)throw std::runtime_error("invalid bind address");
        if(bind(realSocket,reinterpret_cast<sockaddr*>(&addr),sizeof(addr)))throw std::runtime_error("bridge bind failed");
        fcntl(realSocket,F_SETFL,O_NONBLOCK);
        started=Clock(CLOCK_MONOTONIC);Record(Base("started"));
        Simulator::ScheduleNow(&UpdatePositions);Simulator::ScheduleNow(&WriteStatus);Simulator::ScheduleNow(&PollRealSocket);Simulator::ScheduleNow(&Control);
        Simulator::Stop(Seconds(simTime));Simulator::Run();closed=true;WriteStatus();Record(Base("stopped"));evidence.flush();
        Simulator::Destroy();close(realSocket);return invalid||!evidence?1:0;
    }catch(const std::exception& e){std::cerr<<"swarm-air: "<<e.what()<<std::endl;return 1;}
}
