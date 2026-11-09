#pragma once
#include <nlohmann/json.hpp>
#include <filesystem>
#include <random>
#include <set>
#include <iomanip>
#include "../3-Leader-Follower-Drone-Mesh-with-attacker/Attacks/attack_packets.h"
using Json = nlohmann::json;

// Simulation metadata, not bytes transmitted over the modeled radio.
class Provenance : public ns3::Tag {
public:
    uint64_t tx = 0;
    uint32_t sender = 0; // zero is the physical attacker, regardless of MAVLink ID
    static ns3::TypeId GetTypeId() {
        static ns3::TypeId id = ns3::TypeId("SwarmProvenance").SetParent<ns3::Tag>().AddConstructor<Provenance>();
        return id;
    }
    ns3::TypeId GetInstanceTypeId() const override { return GetTypeId(); }
    uint32_t GetSerializedSize() const override { return 12; }
    void Serialize(ns3::TagBuffer b) const override { b.WriteU64(tx); b.WriteU32(sender); }
    void Deserialize(ns3::TagBuffer b) override { tx = b.ReadU64(); sender = b.ReadU32(); }
    void Print(std::ostream& o) const override { o << tx << ":" << sender; }
};

std::string Hex(const std::vector<uint8_t>& bytes) {
    static const char* digits = "0123456789abcdef";
    std::string out;
    for (auto b : bytes) { out += digits[b >> 4]; out += digits[b & 15]; }
    return out;
}
std::vector<uint8_t> Unhex(const std::string& s) {
    if (s.empty() || s.size() > 560 || s.size() % 2) throw std::runtime_error("payload length");
    auto digit = [](char c) -> unsigned {
        if (c >= '0' && c <= '9') return c - '0';
        if (c >= 'a' && c <= 'f') return c - 'a' + 10;
        throw std::runtime_error("payload hex");
    };
    std::vector<uint8_t> out;
    for (size_t i = 0; i < s.size(); i += 2) out.push_back((digit(s[i]) << 4) | digit(s[i+1]));
    return out;
}
std::string NewId() {
    std::random_device rd;
    std::ostringstream out;
    out << std::hex << std::setfill('0');
    for (int i = 0; i < 4; ++i) out << std::setw(8) << rd();
    return out.str();
}
Json ReadJson(const std::string& path) {
    std::ifstream f(path);
    if (!f) return Json::object();
    return Json::parse(f);
}
void AtomicJson(const std::string& path, const Json& value) {
    std::ofstream f(path + ".tmp");
    f << value.dump(); f.close();
    if (!f || std::rename((path + ".tmp").c_str(), path.c_str()))
        throw std::runtime_error("cannot write " + path);
}
