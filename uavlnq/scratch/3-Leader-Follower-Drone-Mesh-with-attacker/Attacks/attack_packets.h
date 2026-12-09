#pragma once
#include <cstdint>
#include <vector>
std::vector<uint8_t> CreateForcedReturnHomePacket(uint8_t target_system);
std::vector<uint8_t> CreateHeartbeatPacket(uint8_t system_id);
namespace swarm_attacks {
struct Emission { uint32_t receiver; uint16_t port; std::vector<uint8_t> bytes; };
constexpr double RTL_INTERVAL = 1.0, RTL_CUTOFF = 100.0;
constexpr double FLOOD_INTERVAL = 0.05, FLOOD_CUTOFF = 180.0;
std::vector<Emission> ForceRTL(const std::vector<uint32_t>& targets);
std::vector<Emission> HeartbeatFlood(uint32_t drones);
}
