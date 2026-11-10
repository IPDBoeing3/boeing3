# boeing3 shared base image  (Sprint 1, backlog task 1.4.1)
#
# One image, pulled by every teammate and reused by every later service
# (drones, ground control, network/jamming, analysis).
#   build : docker compose build base
#   check : docker compose run --rm base boeing3-verify --all
#   shell : docker compose run --rm base
#
# Needs Docker Engine 23+ (BuildKit) and Compose v2.
#
# Stages
#   sysbase    Ubuntu 22.04 + compilers + Python + the non-root `testbed` user
#   ardupilot  clones and compiles ArduCopter SITL (slow; cached unless
#              ARDUPILOT_TAG or the sysbase layer changes)
#   pydeps     network/capture/ns-3/PostgreSQL tools + the pinned Python venv
#              (also the stage used to regenerate constraints.txt)
#   base       everything teammates use; ends with the dependency gate
#
# To pin the OS layer exactly, build with a digest:
#   --build-arg BASE_IMAGE=ubuntu:22.04@sha256:<digest>

ARG BASE_IMAGE=ubuntu:22.04

# hadolint global ignore=DL3008
# DL3008 (pin apt versions): deliberately not done. Ubuntu deletes superseded
# package versions from its archive, so `pkg=1.2-3` pins make old Dockerfiles
# unbuildable. Reproducibility comes from publishing the built image and
# pulling it by tag/digest instead (see README.docker.md).

###############################################################################
# hadolint ignore=DL3006
FROM ${BASE_IMAGE} AS sysbase
###############################################################################
SHELL ["/bin/bash", "-euo", "pipefail", "-c"]
ARG DEBIAN_FRONTEND=noninteractive

ENV LANG=C.UTF-8 \
    LC_ALL=C.UTF-8 \
    TZ=Etc/UTC \
    PYTHONUNBUFFERED=1 \
    PIP_NO_CACHE_DIR=1 \
    PIP_DISABLE_PIP_VERSION_CHECK=1

# Core OS tools, C/C++ toolchain, Python 3.10.
# apt stops with "E: Unable to locate package <name>" if any entry is wrong.
RUN apt-get update \
 && apt-get install -y --no-install-recommends \
      ca-certificates curl wget gnupg git sudo tini tzdata \
      less nano procps psmisc file rsync unzip xz-utils zstd \
      build-essential g++ gawk make ccache pkg-config libtool \
      libxml2-dev libxslt1-dev \
      python3 python3-dev python3-venv python3-pip python-is-python3 \
 && rm -rf /var/lib/apt/lists/*

# Non-root user. Override the IDs to match your host user if bind-mounted
# files come out with the wrong owner (TESTBED_UID / TESTBED_GID in .env).
# Passwordless sudo is deliberate: Docker's cap_add does not reach non-root
# processes, so `tc`, `ip` and `tcpdump` only work through sudo. This is a
# throw-away simulation container, not a hardened service.
ARG TESTBED_UID=1000
ARG TESTBED_GID=1000
RUN groupadd --gid "${TESTBED_GID}" testbed \
 && useradd --uid "${TESTBED_UID}" --gid "${TESTBED_GID}" --create-home --shell /bin/bash testbed \
 && install -d -o testbed -g testbed /opt/venv /opt/ardupilot /workspace /data \
 && echo 'testbed ALL=(ALL) NOPASSWD:ALL' > /etc/sudoers.d/testbed \
 && chmod 0440 /etc/sudoers.d/testbed \
 && visudo -cf /etc/sudoers.d/testbed

ENV VIRTUAL_ENV=/opt/venv \
    ARDUPILOT_HOME=/opt/ardupilot
ENV PATH=/opt/venv/bin:/opt/ardupilot/build/sitl/bin:/opt/ardupilot/Tools/autotest:${PATH}

###############################################################################
FROM sysbase AS ardupilot
###############################################################################
SHELL ["/bin/bash", "-euo", "pipefail", "-c"]
# ArduCopter SITL. Pin a release TAG (Copter-4.7.0, Copter-4.5.7, ...), never a
# branch. `Copter-4.5` is a branch: it already sits past the 4.5.7 release and
# moves whenever a backport lands, so two builds a week apart can differ.
# (There is no `Copter-4.6` or `Copter-4.7` branch at all.)
ARG ARDUPILOT_REPO=https://github.com/ArduPilot/ardupilot.git
ARG ARDUPILOT_TAG=Copter-4.7.0
# Python tools ArduPilot's waf needs at compile time, installed into a
# throw-away venv in this stage only. empy MUST stay on 3.3.x; empy 4 breaks
# the ArduPilot code generators. requirements.txt repeats these pins so SITL
# can also be rebuilt inside a running container - keep the two in step.
ARG ARDUPILOT_BUILD_REQS="empy==3.3.4 pexpect==4.9.0 future==1.0.0 lxml==6.1.3"

USER testbed
WORKDIR /opt/ardupilot

RUN git clone --depth 1 --branch "${ARDUPILOT_TAG}" \
        --recurse-submodules --shallow-submodules --jobs 4 \
        "${ARDUPILOT_REPO}" /opt/ardupilot \
 && git -C /opt/ardupilot submodule status --recursive | tee /tmp/submodules.txt \
 && if grep -q '^[-+U]' /tmp/submodules.txt; then \
        echo "ERROR: ArduPilot submodules above marked -/+/U did not initialise" >&2; exit 1; \
    fi \
 && rm /tmp/submodules.txt

# The venv lives at the same path the final image uses, so the interpreter
# path waf records at configure time is still valid after COPY --from.
RUN python3 -m venv /opt/venv \
 && /opt/venv/bin/pip install ${ARDUPILOT_BUILD_REQS} \
 && ./waf configure --board sitl \
 && ./waf copter \
 && test -x build/sitl/bin/arducopter \
 && echo "${ARDUPILOT_TAG}" > /opt/ardupilot/.boeing3-ardupilot-tag \
 && git -C /opt/ardupilot rev-parse HEAD > /opt/ardupilot/.boeing3-ardupilot-commit

# MAVLink dissector for Wireshark/TShark, generated from THIS ArduPilot tag's
# message definitions with the generator that ships in the same tree (the pip
# pymavlink can lag behind the tag's XML). Lets `tshark -Y mavlink_proto` show
# message names and system IDs in captures (tasks 2.1.3, 7.1.2).
RUN PYTHONPATH=/opt/ardupilot/modules/mavlink /opt/venv/bin/python \
        modules/mavlink/pymavlink/tools/mavgen.py --lang=WLua --wire-protocol=2.0 \
        --output=/opt/ardupilot/build/mavlink_2_ardupilotmega \
        modules/mavlink/message_definitions/v1.0/ardupilotmega.xml > /tmp/mavgen-wlua.log 2>&1 \
    || { cat /tmp/mavgen-wlua.log; exit 1; } \
 && test -s /opt/ardupilot/build/mavlink_2_ardupilotmega.lua \
 && rm -f /tmp/mavgen-wlua.log

###############################################################################
FROM sysbase AS pydeps
###############################################################################
SHELL ["/bin/bash", "-euo", "pipefail", "-c"]
ARG DEBIAN_FRONTEND=noninteractive

# Network emulation + capture, PostgreSQL client, ns-3 build dependencies,
# MAVProxy GUI dependency.
#  - wireshark-common is preseeded so dumpcap is installed with file
#    capabilities and non-root members of the `wireshark` group can capture.
#  - python3-wxgtk4.0 is the only Python library taken from apt (there is no
#    PyPI wheel for wxPython on Linux). It drags in apt's python3-numpy 1.21;
#    the venv below sits in front of it on sys.path, and verify.py proves it.
#  - Set INSTALL_GUI=0 for a smaller, headless image (MAVProxy still works,
#    only its --console / --map windows need wx).
ARG INSTALL_GUI=1
ENV BOEING3_GUI=${INSTALL_GUI}
RUN echo 'wireshark-common wireshark-common/install-setuid boolean true' | debconf-set-selections \
 && apt-get update \
 && apt-get install -y --no-install-recommends \
      iproute2 iputils-ping net-tools ethtool bridge-utils iptables \
      tcpdump tshark socat netcat-openbsd iperf3 libcap2-bin \
      postgresql-client \
      cmake ninja-build libsqlite3-dev sqlite3 libgsl-dev gdb \
 && if [ "${INSTALL_GUI}" = "1" ]; then \
        apt-get install -y --no-install-recommends python3-wxgtk4.0 xterm; \
    fi \
 && rm -rf /var/lib/apt/lists/* \
 && usermod -aG wireshark testbed

# Python environment: one venv, every version pinned.
#   requirements.txt  what we ask for (edit this)
#   constraints.txt   exact versions of everything that got installed (the lock)
# --system-site-packages is on only so the venv can see apt's wx.
ARG PIP_VERSION=25.0.1
COPY --chown=testbed:testbed requirements.txt constraints.txt /opt/boeing3/
USER testbed
RUN python3 -m venv --system-site-packages /opt/venv \
 && /opt/venv/bin/pip install "pip==${PIP_VERSION}" \
 && /opt/venv/bin/pip install --ignore-installed -r /opt/boeing3/requirements.txt -c /opt/boeing3/constraints.txt \
 && /opt/venv/bin/pip check

###############################################################################
FROM pydeps AS base
###############################################################################
SHELL ["/bin/bash", "-euo", "pipefail", "-c"]
# Prebuilt ArduCopter SITL from the builder stage.
COPY --from=ardupilot --chown=testbed:testbed /opt/ardupilot /opt/ardupilot

USER root
RUN install -D -m 0644 /opt/ardupilot/build/mavlink_2_ardupilotmega.lua \
        "/usr/lib/$(gcc -dumpmachine)/wireshark/plugins/mavlink_2_ardupilotmega.lua"

# Ollama CLI/server binary, version-pinned through the official installer.
#  - No service manager runs in a container. The installer copes: without
#    `systemctl` it skips service setup; with it (the GUI packages pull systemd
#    in) it writes a unit file, warns "systemd is not running" and carries on.
#    Either way nothing is started: run `ollama serve` yourself or, better,
#    run the model server as its own compose service.
#  - zstd (installed in sysbase) is REQUIRED: current releases ship as
#    .tar.zst and the installer aborts without it.
#  - OLLAMA_STRIP_GPU=1 deletes bundled GPU runtimes if the release has any in
#    lib/ollama (the testbed is CPU-only); it is a no-op otherwise.
ARG OLLAMA_VERSION=0.35.1
ARG OLLAMA_STRIP_GPU=1
RUN curl -fsSL https://ollama.com/install.sh -o /tmp/ollama-install.sh \
 && OLLAMA_VERSION="${OLLAMA_VERSION}" sh /tmp/ollama-install.sh \
 && rm -f /tmp/ollama-install.sh \
 && if [ "${OLLAMA_STRIP_GPU}" = "1" ]; then \
        find /usr/local/lib/ollama -mindepth 1 -maxdepth 1 -type d \
             \( -name 'cuda*' -o -name 'rocm*' -o -name 'vulkan*' \) -exec rm -rf {} + ; \
    fi \
 && ollama --version

# Dependency gate. If anything the team relies on is missing or at the wrong
# version, the build stops here and prints the name of what is missing.
COPY --chown=testbed:testbed verify.py /opt/boeing3/verify.py
RUN chmod 0755 /opt/boeing3/verify.py \
 && ln -s /opt/boeing3/verify.py /usr/local/bin/boeing3-verify

USER testbed
ENV MAVLINK20=1
WORKDIR /workspace
RUN boeing3-verify --build

ENTRYPOINT ["/usr/bin/tini", "--"]
CMD ["/bin/bash"]
