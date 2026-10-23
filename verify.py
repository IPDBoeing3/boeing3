#!/usr/bin/env python3
"""boeing3 base-image dependency check (backlog task 1.4.1).

Acceptance test for the shared container:
  Pass - every dependency the team relies on is present at its pinned version.
  Fail - exits non-zero and names each missing or wrong dependency.

Usage
  boeing3-verify            static checks (same as --build)
  boeing3-verify --build    static checks; the Dockerfile runs this, so a
                             missing dependency fails `docker build`
  boeing3-verify --runtime  + checks that need a started container with
                             NET_ADMIN / NET_RAW (packet capture, tc/netem)
  boeing3-verify --smoke    + boots one ArduCopter SITL and reads a MAVLink 2
                             heartbeat from it with pymavlink
  boeing3-verify --all      everything above
  boeing3-verify --json     machine-readable result on stdout

Standard library only, so it still runs when the thing that is broken is the
Python environment itself.
"""
from __future__ import annotations

import argparse
import grp
import importlib
import json
import os
import pwd
import re
import shutil
import signal
import subprocess
import sys
import tempfile
import time
from pathlib import Path

try:
    from importlib import metadata as importlib_metadata
except ImportError:  # Python < 3.8
    importlib_metadata = None

BOEING3_DIR = Path(os.environ.get("BOEING3_DIR", "/opt/boeing3"))
REQUIREMENTS = BOEING3_DIR / "requirements.txt"
CONSTRAINTS = BOEING3_DIR / "constraints.txt"
ARDUPILOT_HOME = Path(os.environ.get("ARDUPILOT_HOME", "/opt/ardupilot"))
VENV = Path(os.environ.get("VIRTUAL_ENV", "/opt/venv"))

EXPECTED_UBUNTU = "22.04"
MIN_PYTHON = (3, 10)

# --------------------------------------------------------------------------
# The contract. Edit these tables when the team adds or drops a dependency.
# --------------------------------------------------------------------------

# (name shown on failure, executable, args that prove it runs, where it comes from)
# args=None means: only check that the file is on PATH.
COMMANDS = [
    ("git",              "git",        ["--version"],  "apt: git"),
    ("gcc",              "gcc",        ["--version"],  "apt: build-essential"),
    ("g++",              "g++",        ["--version"],  "apt: g++"),
    ("make",             "make",       ["--version"],  "apt: make"),
    ("ccache",           "ccache",     ["--version"],  "apt: ccache"),
    ("cmake (ns-3)",     "cmake",      ["--version"],  "apt: cmake"),
    ("ninja (ns-3)",     "ninja",      ["--version"],  "apt: ninja-build"),
    ("iproute2: ip",     "ip",         ["-V"],         "apt: iproute2"),
    ("iproute2: tc",     "tc",         ["-V"],         "apt: iproute2"),
    ("tcpdump",          "tcpdump",    ["--version"],  "apt: tcpdump"),
    ("tshark",           "tshark",     ["--version"],  "apt: tshark"),
    # dumpcap carries file capabilities (cap_net_admin,cap_net_raw=eip), so a
    # non-root user cannot even exec it unless the container was started with
    # NET_ADMIN + NET_RAW. `docker build` never has those, so only its presence
    # is checked here; --runtime actually captures with it.
    ("dumpcap",          "dumpcap",    None,           "apt: wireshark-common"),
    ("PostgreSQL psql",  "psql",       ["--version"],  "apt: postgresql-client"),
    ("pg_isready",       "pg_isready", ["--version"],  "apt: postgresql-client"),
    ("ollama",           "ollama",     ["--version"],  "Dockerfile: Ollama install step"),
    ("MAVProxy",         "mavproxy.py", ["--version"], "pip: MAVProxy"),
    ("sim_vehicle.py",   "sim_vehicle.py", ["--help"], "Dockerfile: ArduPilot stage"),
    ("sudo",             "sudo",       ["--version"],  "apt: sudo"),
]

# (distribution name on PyPI, import name, what it is for)
PYTHON_PACKAGES = [
    ("pymavlink",  "pymavlink",  "MAVLink 2 library"),
    ("MAVProxy",   "MAVProxy",   "ground control station"),
    ("pyserial",   "serial",     "MAVProxy dependency"),
    ("opencv-python-headless", "cv2", "MAVProxy --map window"),
    ("numpy",      "numpy",      "analysis"),
    ("pandas",     "pandas",     "analysis"),
    ("matplotlib", "matplotlib", "plots"),
    ("Flask",      "flask",      "run-data API (task 2.1.4)"),
    ("psycopg",    "psycopg",    "PostgreSQL driver (task 2.1.4)"),
    ("pytest",     "pytest",     "unit tests (tasks 2.1.6, 1.5.4)"),
    ("empy",       "em",         "ArduPilot code generator (must be 3.3.x)"),
    ("pexpect",    "pexpect",    "ArduPilot sim_vehicle / autotest"),
    ("future",     "future",     "pymavlink dependency"),
]

# Files that must exist inside the ArduPilot tree.
ARDUPILOT_FILES = [
    ("ArduCopter SITL binary", "build/sitl/bin/arducopter", True),
    ("sim_vehicle.py",         "Tools/autotest/sim_vehicle.py", False),
    ("copter default params",  "Tools/autotest/default_params/copter.parm", False),
    ("MAVLink message XML",    "modules/mavlink/message_definitions/v1.0/ardupilotmega.xml", False),
]

# Never pinned in constraints.txt: they belong to the venv bootstrap itself.
LOCK_EXEMPT = {"pip", "setuptools", "wheel", "pkg-resources", "pkg_resources", "distribute"}

CAP_NET_ADMIN = 12
CAP_NET_RAW = 13

# --------------------------------------------------------------------------


class Report:
    def __init__(self, quiet=False):
        self.rows = []
        self.quiet = quiet

    def add(self, status, name, detail=""):
        self.rows.append({"status": status, "name": name, "detail": detail})
        if not self.quiet:
            tag = {"ok": "[ OK ]", "fail": "[FAIL]", "warn": "[WARN]", "skip": "[SKIP]"}[status]
            print(f"{tag} {name:<28} {detail}", flush=True)

    def ok(self, name, detail=""):
        self.add("ok", name, detail)

    def fail(self, name, detail=""):
        self.add("fail", name, detail)

    def warn(self, name, detail=""):
        self.add("warn", name, detail)

    def skip(self, name, detail=""):
        self.add("skip", name, detail)

    def section(self, title):
        if not self.quiet:
            print(f"\n== {title}", flush=True)

    @property
    def failures(self):
        return [r for r in self.rows if r["status"] == "fail"]


def run(cmd, timeout=30, **kw):
    """Run a command, return (returncode, combined output). Never raises."""
    try:
        p = subprocess.run(cmd, stdout=subprocess.PIPE, stderr=subprocess.STDOUT,
                           timeout=timeout, text=True, errors="replace", **kw)
        return p.returncode, p.stdout.strip()
    except FileNotFoundError:
        return 127, f"{cmd[0]}: not found"
    except PermissionError as e:
        return 126, f"{cmd[0]}: {e.strerror}"
    except subprocess.TimeoutExpired:
        return 124, f"timed out after {timeout}s"
    except OSError as e:
        return 126, f"{cmd[0]}: {e.strerror}"


def first_line(text):
    for line in text.splitlines():
        if line.strip():
            return line.strip()[:90]
    return ""


def canon(name):
    """PEP 503 normalised project name."""
    return re.sub(r"[-_.]+", "-", name).lower()


def parse_pins(path):
    """Return {canonical name: version} for every `name==version` line."""
    pins, bad = {}, []
    if not path.is_file():
        return None, bad
    for raw in path.read_text().splitlines():
        line = raw.split("#", 1)[0].strip()
        if not line or line.startswith("-"):
            continue
        line = line.split(";", 1)[0].strip()
        m = re.fullmatch(r"([A-Za-z0-9][A-Za-z0-9._-]*)(\[[^\]]*\])?\s*==\s*([^\s=<>!~,]+)", line)
        if m:
            pins[canon(m.group(1))] = m.group(3)
        else:
            bad.append(raw.strip())
    return pins, bad


# ------------------------------------------------------------------ static


def check_platform(rep):
    rep.section("Platform")
    osr = {}
    try:
        for line in Path("/etc/os-release").read_text().splitlines():
            if "=" in line:
                k, v = line.split("=", 1)
                osr[k] = v.strip('"')
    except OSError:
        pass
    if osr.get("ID") == "ubuntu" and osr.get("VERSION_ID") == EXPECTED_UBUNTU:
        rep.ok("Ubuntu " + EXPECTED_UBUNTU, osr.get("PRETTY_NAME", ""))
    else:
        rep.fail("Ubuntu " + EXPECTED_UBUNTU,
                 f"found {osr.get('PRETTY_NAME', 'unknown OS')}; the base image must be ubuntu:{EXPECTED_UBUNTU}")

    v = sys.version_info
    if (v.major, v.minor) >= MIN_PYTHON:
        rep.ok("Python 3", f"{v.major}.{v.minor}.{v.micro} at {sys.executable}")
    else:
        rep.fail("Python 3", f"need >= {MIN_PYTHON[0]}.{MIN_PYTHON[1]}, found {v.major}.{v.minor}")

    if Path(sys.prefix).resolve() == VENV.resolve():
        rep.ok("virtualenv", str(VENV))
    else:
        rep.fail("virtualenv",
                 f"running from {sys.prefix}, expected {VENV}; put {VENV}/bin first on PATH")

    try:
        user = pwd.getpwuid(os.getuid()).pw_name
    except KeyError:
        user = str(os.getuid())
    rep.ok("user", f"{user} (uid {os.getuid()})")


def check_commands(rep):
    rep.section("Command-line tools")
    for name, exe, args, source in COMMANDS:
        path = shutil.which(exe)
        if not path:
            rep.fail(name, f"MISSING command '{exe}'  ->  {source}")
            continue
        if args is None:
            rep.ok(name, f"{path} (executed by --runtime)")
            continue
        rc, out = run([path] + args, timeout=60)
        if rc != 0:
            rep.fail(name, f"'{exe} {' '.join(args)}' exited {rc}: {first_line(out)}  ->  {source}")
        else:
            rep.ok(name, first_line(out))


def check_ardupilot(rep):
    rep.section("ArduPilot SITL")
    if not ARDUPILOT_HOME.is_dir():
        rep.fail("ArduPilot", f"MISSING directory {ARDUPILOT_HOME}  ->  Dockerfile: ArduPilot stage")
        return
    for name, rel, must_exec in ARDUPILOT_FILES:
        p = ARDUPILOT_HOME / rel
        if not p.is_file():
            rep.fail(name, f"MISSING {p}  ->  Dockerfile: ArduPilot stage")
        elif must_exec and not os.access(p, os.X_OK):
            rep.fail(name, f"{p} is not executable")
        else:
            rep.ok(name, str(p))
    tag_file = ARDUPILOT_HOME / ".boeing3-ardupilot-tag"
    commit_file = ARDUPILOT_HOME / ".boeing3-ardupilot-commit"
    if tag_file.is_file():
        tag = tag_file.read_text().strip()
        commit = commit_file.read_text().strip()[:12] if commit_file.is_file() else "?"
        rep.ok("ArduPilot version", f"{tag} (commit {commit})")
        if not re.search(r"\d+\.\d+\.\d+", tag):
            rep.warn("ArduPilot pin", f"'{tag}' looks like a branch, not a release tag; branches move")
    else:
        rep.fail("ArduPilot version", f"MISSING {tag_file}; image was not built by the boeing3 Dockerfile")
    if shutil.which("arducopter") is None:
        rep.fail("arducopter on PATH", "MISSING command 'arducopter'  ->  add build/sitl/bin to PATH in the Dockerfile")
    else:
        rep.ok("arducopter on PATH", shutil.which("arducopter"))
    if shutil.which("tshark"):
        rc, out = run(["tshark", "-G", "protocols"], timeout=60)
        if "mavlink_proto" in out:
            rep.ok("TShark MAVLink dissector", "mavlink_proto registered (generated from this ArduPilot tag)")
        else:
            rep.fail("TShark MAVLink dissector",
                     "MISSING Lua plugin mavlink_2_ardupilotmega.lua  ->  Dockerfile: mavgen --lang=WLua step")
    binary = ARDUPILOT_HOME / "build/sitl/bin/arducopter"
    if binary.is_file():
        rc, out = run([str(binary), "--help"], timeout=30)
        if "--model" in out or "--home" in out:
            rep.ok("arducopter runs", "prints its option list")
        else:
            rep.fail("arducopter runs", f"exit {rc}: {first_line(out)}")


def check_python(rep):
    rep.section("Python packages (pinned)")
    if importlib_metadata is None:
        rep.fail("importlib.metadata", "Python too old")
        return
    pins, bad = parse_pins(REQUIREMENTS)
    if pins is None:
        rep.fail("requirements.txt", f"MISSING {REQUIREMENTS}")
        pins = {}
    else:
        for line in bad:
            rep.fail("requirements.txt", f"not pinned with '==': {line}")

    venv_root = str(VENV.resolve())
    for dist, module, purpose in PYTHON_PACKAGES:
        key = canon(dist)
        try:
            mod = importlib.import_module(module)
        except Exception as e:  # ImportError or a broken native extension
            rep.fail(dist, f"MISSING python package '{dist}' (import {module}: {type(e).__name__}: {e})"
                           f"  ->  add `{dist}==<version>` to requirements.txt  [{purpose}]")
            continue
        try:
            version = importlib_metadata.version(dist)
        except importlib_metadata.PackageNotFoundError:
            version = getattr(mod, "__version__", "unknown")
        where = os.path.realpath(getattr(mod, "__file__", "") or "")
        want = pins.get(key)
        if want is None:
            rep.fail(dist, f"'{dist}' is importable ({version}) but has no `==` pin in requirements.txt")
        elif version != want:
            rep.fail(dist, f"version {version} installed, requirements.txt pins {want}")
        elif not where.startswith(venv_root + os.sep):
            rep.fail(dist, f"SHADOWED: imported from {where}, not from {VENV} (apt copy is winning)")
        else:
            rep.ok(dist, f"{version}")

    # Every pin in requirements.txt must actually be installed at that version.
    known = {canon(d) for d, _, _ in PYTHON_PACKAGES}
    for key, want in sorted(pins.items()):
        if key in known:
            continue
        try:
            got = importlib_metadata.version(key)
        except importlib_metadata.PackageNotFoundError:
            rep.fail(key, f"MISSING python package '{key}' (pinned {want} in requirements.txt but not installed)")
            continue
        if got != want:
            rep.fail(key, f"version {got} installed, requirements.txt pins {want}")
        else:
            rep.ok(key, got)

    # GUI dependency of MAVProxy (console / map windows). Comes from apt.
    want_gui = os.environ.get("BOEING3_GUI", "1") == "1"
    try:
        wx = importlib.import_module("wx")
        rep.ok("wxPython (MAVProxy GUI)", f"{wx.version()}")
    except Exception as e:
        if want_gui:
            rep.fail("wxPython (MAVProxy GUI)",
                     f"MISSING python module 'wx' ({type(e).__name__}: {e})  ->  apt: python3-wxgtk4.0")
        else:
            rep.skip("wxPython (MAVProxy GUI)", "image built with INSTALL_GUI=0")

    # MAVLink 2 framing really is what pymavlink produces.
    try:
        os.environ["MAVLINK20"] = "1"
        from pymavlink.dialects.v20 import ardupilotmega as mav2
        m = mav2.MAVLink(None, srcSystem=1, srcComponent=1)
        buf = m.heartbeat_encode(mav2.MAV_TYPE_QUADROTOR, mav2.MAV_AUTOPILOT_ARDUPILOTMEGA, 0, 0, 0).pack(m)
        if buf[0] == 0xFD and mav2.WIRE_PROTOCOL_VERSION == "2.0":
            rep.ok("MAVLink 2 framing", "pymavlink v20 dialect packs 0xFD frames")
        else:
            rep.fail("MAVLink 2 framing", f"start byte {buf[0]:#x}, wire protocol {mav2.WIRE_PROTOCOL_VERSION}")
    except Exception as e:
        rep.fail("MAVLink 2 framing", f"pymavlink v20 dialect unusable: {type(e).__name__}: {e}")


def check_lock(rep):
    rep.section("Lock file")
    if importlib_metadata is None:
        return
    locked, bad = parse_pins(CONSTRAINTS)
    if locked is None:
        rep.fail("constraints.txt", f"MISSING {CONSTRAINTS}")
        return
    for line in bad:
        rep.fail("constraints.txt", f"not pinned with '==': {line}")
    site = [str(p) for p in VENV.glob("lib/python*/site-packages")]
    unlocked, drift, seen = [], [], 0
    for d in importlib_metadata.distributions(path=site):
        name = d.metadata["Name"]
        if not name or canon(name) in LOCK_EXEMPT:
            continue
        seen += 1
        want = locked.get(canon(name))
        if want is None:
            unlocked.append(f"{name}=={d.version}")
        elif want != d.version:
            drift.append(f"{name} {d.version} (constraints.txt says {want})")
    for item in sorted(unlocked):
        rep.fail("unlocked package", f"{item} is installed but not in constraints.txt; add that exact line")
    for item in sorted(drift):
        rep.fail("lock drift", item)
    reqs, _ = parse_pins(REQUIREMENTS)
    for key, want in sorted((reqs or {}).items()):
        if locked.get(key) not in (None, want):
            rep.fail("lock drift", f"{key}: requirements.txt pins {want}, constraints.txt pins {locked[key]}")
    if not unlocked and not drift:
        rep.ok("constraints.txt", f"all {seen} packages in {VENV} are locked to an exact version")

    # apt copies of pinned packages are tolerated only if the venv copy wins.
    shadowed = []
    for key in sorted(reqs or {}):
        for d in importlib_metadata.distributions(path=["/usr/lib/python3/dist-packages"]):
            if canon(d.metadata["Name"] or "") == key:
                shadowed.append(f"{key} {d.version}")
    if shadowed:
        rep.warn("apt duplicates", "also present from apt, behind the venv on sys.path: " + ", ".join(shadowed))


def check_capture_setup(rep):
    rep.section("Capture permissions (static)")
    user = pwd.getpwuid(os.getuid()).pw_name
    try:
        members = grp.getgrnam("wireshark").gr_mem
    except KeyError:
        rep.fail("wireshark group", "MISSING group 'wireshark'  ->  preseed wireshark-common/install-setuid=true")
        return
    if os.getuid() == 0 or user in members:
        rep.ok("wireshark group", f"{user} can run dumpcap")
    else:
        rep.fail("wireshark group", f"user '{user}' is not in group 'wireshark'  ->  usermod -aG wireshark {user}")
    dumpcap = shutil.which("dumpcap")
    getcap = shutil.which("getcap") or "/usr/sbin/getcap"
    if dumpcap:
        rc, out = run([getcap, dumpcap])
        if "cap_net_raw" in out:
            rep.ok("dumpcap capabilities", out.split(" ", 1)[-1] if " " in out else out)
        else:
            rep.fail("dumpcap capabilities",
                     f"{dumpcap} has no file capabilities ({first_line(out) or 'none'}); non-root capture will fail")


# ----------------------------------------------------------------- runtime


def bounding_caps():
    try:
        for line in Path("/proc/self/status").read_text().splitlines():
            if line.startswith("CapBnd:"):
                return int(line.split()[1], 16)
    except OSError:
        pass
    return 0


def sudo_prefix():
    return [] if os.getuid() == 0 else ["sudo", "-n"]


def check_runtime(rep):
    rep.section("Runtime (needs cap_add: NET_ADMIN, NET_RAW)")
    caps = bounding_caps()
    have_admin = bool(caps >> CAP_NET_ADMIN & 1)
    have_raw = bool(caps >> CAP_NET_RAW & 1)
    for label, have in (("NET_ADMIN", have_admin), ("NET_RAW", have_raw)):
        if have:
            rep.ok(f"capability {label}", "granted to this container")
        else:
            rep.fail(f"capability {label}",
                     f"MISSING container capability {label}  ->  start with docker compose, or docker run --cap-add {label}")

    with tempfile.TemporaryDirectory() as tmp:
        # Non-root capture through dumpcap's file capabilities.
        pcap = os.path.join(tmp, "lo.pcapng")
        rc, out = run(["dumpcap", "-q", "-i", "lo", "-a", "duration:1", "-w", pcap], timeout=20)
        if rc == 0 and os.path.exists(pcap):
            rep.ok("capture as non-root", f"dumpcap wrote {os.path.getsize(pcap)} bytes from lo")
        else:
            rep.fail("capture as non-root", f"dumpcap exit {rc}: {first_line(out)}")

        rc, out = run(["tshark", "-D"], timeout=20)
        if rc == 0 and out:
            rep.ok("tshark interfaces", ", ".join(l.split(". ", 1)[-1].split(" ")[0] for l in out.splitlines()[:4]))
        else:
            rep.fail("tshark interfaces", f"tshark -D exit {rc}: {first_line(out)}")

        # tcpdump has no file capabilities on Ubuntu, so non-root needs sudo.
        tpcap = os.path.join(tmp, "t.pcap")
        try:
            td = subprocess.Popen(sudo_prefix() + ["tcpdump", "-i", "lo", "-c", "1", "-w", tpcap, "udp"],
                                  stdout=subprocess.PIPE, stderr=subprocess.STDOUT, text=True)
            import socket
            sock = socket.socket(socket.AF_INET, socket.SOCK_DGRAM)
            deadline = time.time() + 15
            while td.poll() is None and time.time() < deadline:
                sock.sendto(b"boeing3-verify", ("127.0.0.1", 49999))
                time.sleep(0.2)
            sock.close()
            if td.poll() is None:
                td.kill()
            out = (td.communicate()[0] or "").strip()
            rc = td.returncode
        except OSError as e:
            rc, out = 127, str(e)
        if rc == 0:
            rep.ok("tcpdump", "captured a UDP packet on lo (via sudo)")
        else:
            rep.fail("tcpdump", f"exit {rc}: {first_line(out)}")

    # tc on this container's own loopback. Never touches the host.
    # Two steps so "no permission" and "host kernel has no netem" stay separate.
    tc = sudo_prefix() + ["tc"]
    run(tc + ["qdisc", "del", "dev", "lo", "root"])
    rc, out = run(tc + ["qdisc", "add", "dev", "lo", "root", "pfifo", "limit", "1000"])
    run(tc + ["qdisc", "del", "dev", "lo", "root"])
    if rc == 0:
        rep.ok("tc qdisc (NET_ADMIN)", "can add and remove a qdisc via sudo")
    elif "not permitted" in out.lower():
        rep.fail("tc qdisc (NET_ADMIN)", "Operation not permitted  ->  container needs cap_add: NET_ADMIN")
    else:
        rep.fail("tc qdisc (NET_ADMIN)", first_line(out))

    rc, out = run(tc + ["qdisc", "add", "dev", "lo", "root", "netem", "delay", "5ms", "loss", "1%"])
    if rc == 0:
        _, shown = run(tc + ["qdisc", "show", "dev", "lo"])
        run(tc + ["qdisc", "del", "dev", "lo", "root"])
        rep.ok("tc netem", first_line(shown))
    else:
        low = out.lower()
        if "not permitted" in low:
            rep.fail("tc netem", "Operation not permitted  ->  container needs cap_add: NET_ADMIN")
        elif "unknown" in low or "no such file" in low or "not supported" in low:
            rep.fail("tc netem",
                     "MISSING kernel module sch_netem in the Docker HOST kernel (cannot be fixed inside the image)"
                     "  ->  native Linux: `sudo modprobe sch_netem`; WSL2 / Docker Desktop: use a kernel that "
                     f"includes it.  [{first_line(out)}]")
        else:
            rep.fail("tc netem", first_line(out))

    if os.path.exists("/dev/net/tun"):
        rep.ok("/dev/net/tun", "present (ns-3 tap-bridge can attach)")
    else:
        rep.warn("/dev/net/tun", "absent; only the ns-3 container needs it (devices: [/dev/net/tun])")


def check_smoke(rep):
    rep.section("Smoke test: one ArduCopter SITL + pymavlink heartbeat")
    binary = ARDUPILOT_HOME / "build/sitl/bin/arducopter"
    params = ARDUPILOT_HOME / "Tools/autotest/default_params/copter.parm"
    if not binary.is_file():
        rep.fail("SITL heartbeat", f"MISSING {binary}")
        return
    try:
        os.environ["MAVLINK20"] = "1"
        from pymavlink import mavutil
    except Exception as e:
        rep.fail("SITL heartbeat", f"MISSING python package 'pymavlink' ({e})")
        return
    with tempfile.TemporaryDirectory() as tmp:
        log = open(os.path.join(tmp, "sitl.log"), "w")
        proc = subprocess.Popen(
            [str(binary), "--model", "+", "--speedup", "1", "-I0",
             "--home", "37.2296,-80.4139,634,0", "--defaults", str(params)],
            cwd=tmp, stdout=log, stderr=subprocess.STDOUT, start_new_session=True)
        conn = None
        try:
            deadline = time.time() + 60
            while time.time() < deadline and conn is None:
                if proc.poll() is not None:
                    break
                try:
                    conn = mavutil.mavlink_connection("tcp:127.0.0.1:5760", retries=1)
                except Exception:
                    time.sleep(1)
            if conn is None:
                log.flush()
                tail = first_line("\n".join(Path(log.name).read_text().splitlines()[-3:]))
                rep.fail("SITL heartbeat", f"could not connect to SITL on tcp:5760 ({tail})")
                return
            hb = conn.wait_heartbeat(timeout=60)
            if hb is None:
                rep.fail("SITL heartbeat", "connected, but no HEARTBEAT within 60 s")
                return
            start = hb.get_msgbuf()[0]
            detail = (f"sysid {conn.target_system}, type {hb.type}, autopilot {hb.autopilot}, "
                      f"frame start {start:#x}")
            if start == 0xFD:
                rep.ok("SITL heartbeat", detail + " (MAVLink 2)")
            else:
                rep.fail("SITL heartbeat", detail + " - expected 0xfd (MAVLink 2)")
        finally:
            if conn is not None:
                try:
                    conn.close()
                except Exception:
                    pass
            try:
                os.killpg(proc.pid, signal.SIGTERM)
                proc.wait(timeout=10)
            except Exception:
                try:
                    os.killpg(proc.pid, signal.SIGKILL)
                except Exception:
                    pass
            log.close()


# -------------------------------------------------------------------- main


def main(argv=None):
    ap = argparse.ArgumentParser(description="boeing3 base-image dependency check")
    ap.add_argument("--build", action="store_true", help="static checks only (default)")
    ap.add_argument("--runtime", action="store_true", help="add capture / tc checks (needs NET_ADMIN, NET_RAW)")
    ap.add_argument("--smoke", action="store_true", help="add a one-drone SITL heartbeat test")
    ap.add_argument("--all", action="store_true", help="static + runtime + smoke")
    ap.add_argument("--json", action="store_true", help="print a JSON report instead of text")
    args = ap.parse_args(argv)

    rep = Report(quiet=args.json)
    check_platform(rep)
    check_commands(rep)
    check_ardupilot(rep)
    check_python(rep)
    check_lock(rep)
    check_capture_setup(rep)
    if args.runtime or args.all:
        check_runtime(rep)
    if args.smoke or args.all:
        check_smoke(rep)

    failures = rep.failures
    names = sorted({f["name"] for f in failures})
    if args.json:
        print(json.dumps({"passed": not failures, "failed": names, "checks": rep.rows}, indent=2))
    else:
        counts = {s: sum(1 for r in rep.rows if r["status"] == s) for s in ("ok", "warn", "skip", "fail")}
        print()
        if failures:
            print(f"RESULT: FAIL - {len(failures)} problem(s): {', '.join(names)}")
            for f in failures:
                print(f"  - {f['name']}: {f['detail']}")
        else:
            print(f"RESULT: PASS - {counts['ok']} checks passed"
                  + (f", {counts['warn']} warning(s)" if counts["warn"] else "")
                  + (f", {counts['skip']} skipped" if counts["skip"] else ""))
    return 1 if failures else 0


if __name__ == "__main__":
    sys.exit(main())
