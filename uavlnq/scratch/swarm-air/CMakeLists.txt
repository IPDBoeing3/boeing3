# scratch/swarm-air/CMakeLists.txt
# Builds the swarm radio: UAVLnQ's Wi-Fi mesh as the link between the drone containers.

# The MAVLink C library, for the attack frame builders (mitm_attacks.cc). Same path UAVLnQ's own
# attacker scenario uses. No zmq here: we lifted only the self-contained builders.
include_directories(
  ${CMAKE_CURRENT_SOURCE_DIR}
  ${PROJECT_SOURCE_DIR}/c_library_v2
)

# MAVLink's packed structs trip these warnings; quiet them as the attacker scenario does.
add_compile_options(
  -Wno-pedantic
  -Wno-address-of-packed-member
  -Wno-sign-compare
)

get_filename_component(absdir ${CMAKE_CURRENT_SOURCE_DIR} ABSOLUTE)
string(REPLACE "${PROJECT_SOURCE_DIR}" "${CMAKE_OUTPUT_DIRECTORY}" scratch_directory ${absdir})

build_exec(
  EXECNAME swarm_air
  EXECNAME_PREFIX scratch_
  SOURCE_FILES ${CMAKE_CURRENT_SOURCE_DIR}/main.cc ${CMAKE_CURRENT_SOURCE_DIR}/mitm_attacks.cc
  LIBRARIES_TO_LINK "${ns3-libs}" "${ns3-contrib-libs}"
  EXECUTABLE_DIRECTORY_PATH ${scratch_directory}/
)
