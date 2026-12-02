// mitm_attacks.h
// Self-contained MAVLink frame builders, lifted from UAVLnQ's Attacks/attacks.cc so the swarm radio can
// inject fabricated frames into the mesh. Only the pure builders are here - no zmq, no ns-3, no externs -
// so this file depends on nothing but the MAVLink C library.
#pragma once
#include <cstdint>
#include <vector>

// A HEARTBEAT from the given system id (an ArduPilot quadrotor, up and active).
std::vector<uint8_t> CreateHeartbeatPacket(uint8_t system_id);

// A GLOBAL_POSITION_INT placing the given system id at lat/lon (degrees) and alt (metres AMSL).
std::vector<uint8_t> CreateQgcLocationSpoofPacket(uint8_t system_id, double lat, double lon, double alt);

// A full set for one fake drone: HEARTBEAT, SYS_STATUS, GPS_RAW_INT and GLOBAL_POSITION_INT.
std::vector<std::vector<uint8_t>> CreateComprehensiveSpoofedDronePackets(uint8_t system_id, double lat, double lon,
                                                                         double alt_m);

// Command frames, spoofed as if from a ground station (sysid 255). These only do anything if a compromised
// companion forwards them from the mesh to its autopilot - radio access alone can't reach the flight controller.
// All six are lifted for the command attacks; force-disarm is the first one wired up.
std::vector<uint8_t> CreateForcedDisarmPacket(uint8_t target_system);        // COMMAND_LONG: force-disarm
std::vector<uint8_t> CreateFlightTerminationPacket(uint8_t target_system);   // COMMAND_LONG: flight termination
std::vector<uint8_t> CreateForcedReturnHomePacket(uint8_t target_system);    // SET_MODE: force RTL
std::vector<uint8_t> CreateSetHomePositionPacket(uint8_t target_system, double lat, double lon, double alt);  // COMMAND_LONG: hijack home
std::vector<uint8_t> CreateChangeSpeedPacket(uint8_t target_system, float speedType, float speed);            // COMMAND_LONG: change speed
std::vector<uint8_t> CreateMavlinkMissionPacket(uint8_t target_system, uint8_t target_component,
                                                float lat, float lon, float alt);                             // MISSION_ITEM
