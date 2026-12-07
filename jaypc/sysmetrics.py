"""System readings + Windows events for JAY's metrics service.  Author: sugaredhat.  (metrics-v1)

Every 30 s:  metrics/<name>        {"name","kind":"pc","ts","m":{...},"top":[...],"info":{...}}
On events:   metrics/<name>/event  {"name","ts","kind","severity","title","detail"}

Readings: CPU (total, busiest core, clock), RAM, swap, every fixed drive's fullness, disk and
network speed, battery (level, charging, health, cycles), NVIDIA GPU (load, temp, memory),
process count, uptime, top processes.
Events: boots, unexpected shutdowns (Kernel-Power 41 / EventLog 6008), blue screens, WHEA
hardware errors, disk/NTFS errors, app crashes and hangs, other Critical/Error entries in the
System and Application logs.
"""
import json
import os
import re
import shutil
import subprocess
import sys
import tempfile
import time
import xml.etree.ElementTree as ET

try:
    import psutil
except Exception:          # metrics simply stay off without it
    psutil = None

WIN = sys.platform == "win32"
NO_WINDOW = getattr(subprocess, "CREATE_NO_WINDOW", 0)
NS = {"e": "http://schemas.microsoft.com/win/2004/08/events/event"}
SKIP_NIC = re.compile(r"loopback|vethernet|isatap|teredo|pseudo|bluetooth", re.I)


def _run(argv, timeout=20):
    try:
        p = subprocess.run(argv, capture_output=True, text=True, timeout=timeout, creationflags=NO_WINDOW,
                           encoding="utf-8", errors="replace")
        return p.returncode, p.stdout
    except (OSError, subprocess.TimeoutExpired):
        return -1, ""


class Collector:
    def __init__(self, name):
        self.name = name
        self.prev = {}
        self.procs = {}
        self.ncpu = (psutil.cpu_count() if psutil else os.cpu_count()) or 1
        self.info = {}
        self.info_at = 0
        if psutil:
            psutil.cpu_percent(None)
            psutil.cpu_percent(None, percpu=True)

    def available(self):
        return psutil is not None

    def _rate(self, key, counters):
        now = time.time()
        prev = self.prev.get(key)
        self.prev[key] = (now, counters)
        if not prev:
            return None
        dt = now - prev[0]
        return {k: max(0.0, (v - prev[1].get(k, v)) / dt) for k, v in counters.items()} if dt > 0 else None

    def sample(self):
        m = {}
        m["cpu"] = round(psutil.cpu_percent(None), 1)
        cores = psutil.cpu_percent(None, percpu=True)
        if cores:
            m["cpu_core_max"] = round(max(cores), 1)
        try:
            f = psutil.cpu_freq()
            if f and f.current:
                m["cpu_mhz"] = round(f.current)
        except Exception:
            pass
        vm, sw = psutil.virtual_memory(), psutil.swap_memory()
        m["mem"], m["mem_used_gb"] = round(vm.percent, 1), round((vm.total - vm.available) / 1e9, 2)
        if sw.total:
            m["swap"] = round(sw.percent, 1)
        for p in psutil.disk_partitions(all=False):
            if "cdrom" in p.opts or not p.fstype:
                continue
            try:
                u = psutil.disk_usage(p.mountpoint)
            except OSError:
                continue
            if u.total > 1 << 30:
                m[f"disk:{p.mountpoint.rstrip(chr(92)).rstrip('/') or '/'}"] = round(u.percent, 1)
        io = psutil.disk_io_counters()
        if io:
            r = self._rate("disk", {"r": io.read_bytes, "w": io.write_bytes})
            if r:
                m["disk_read"], m["disk_write"] = round(r["r"] / 1e6, 2), round(r["w"] / 1e6, 2)
        rx = tx = 0
        for nic, c in (psutil.net_io_counters(pernic=True) or {}).items():
            if not SKIP_NIC.search(nic):
                rx += c.bytes_recv; tx += c.bytes_sent
        r = self._rate("net", {"rx": rx, "tx": tx})
        if r:
            m["net_rx"], m["net_tx"] = round(r["rx"] / 1e6, 3), round(r["tx"] / 1e6, 3)
        try:
            b = psutil.sensors_battery()
            if b is not None:
                m["battery"], m["charging"] = round(b.percent), 1 if b.power_plugged else 0
        except Exception:
            pass
        self._gpu(m)
        m["uptime_h"] = round((time.time() - psutil.boot_time()) / 3600, 2)
        top, n = self._top()
        m["procs"] = n
        if time.time() - self.info_at > 6 * 3600:
            self.info = self._info()
            self.info_at = time.time()
        return {"name": self.name, "kind": "pc", "ts": int(time.time()), "m": m, "top": top, "info": self.info}

    def _gpu(self, m):
        if not shutil.which("nvidia-smi"):
            return
        rc, out = _run(["nvidia-smi", "--query-gpu=utilization.gpu,temperature.gpu,memory.used,memory.total",
                        "--format=csv,noheader,nounits"], timeout=10)
        try:
            u, t, used, total = [float(x) for x in out.splitlines()[0].split(",")]
            m["gpu"], m["gpu_temp"] = u, t
            m["gpu_mem"] = round(100.0 * used / total, 1) if total else 0
        except (ValueError, IndexError):
            pass

    def _top(self, n=8):
        rows, seen = [], set()
        for p in psutil.process_iter(["name", "memory_info"]):
            seen.add(p.pid)
            proc = self.procs.get(p.pid)
            if proc is None:
                self.procs[p.pid] = p
                try:
                    p.cpu_percent(None)                      # first call primes it
                except Exception:
                    pass
                continue
            try:
                cpu = proc.cpu_percent(None) / self.ncpu     # % of the whole machine
                mem = (p.info.get("memory_info").rss if p.info.get("memory_info") else 0) / 1048576
                rows.append({"name": p.info.get("name") or "?", "pid": p.pid, "cpu": round(cpu, 1),
                             "mem_mb": round(mem)})
            except Exception:
                pass
        for pid in list(self.procs):
            if pid not in seen:
                del self.procs[pid]
        rows = [r for r in rows if r["name"] not in ("System Idle Process", "Idle")]
        rows.sort(key=lambda r: (r["cpu"], r["mem_mb"]), reverse=True)
        return rows[:n], len(seen)

    def _info(self):
        import platform
        info = {"host": platform.node(), "os": f"{platform.system()} {platform.release()} ({platform.version()})",
                "cpu_model": platform.processor(), "cores": self.ncpu,
                "ram_gb": round(psutil.virtual_memory().total / 1e9, 1)}
        info.update(battery_report())
        return info


def battery_report():
    """Battery health + cycle count from `powercfg /batteryreport` (no admin needed)."""
    if not WIN or not psutil or psutil.sensors_battery() is None:
        return {}
    out = os.path.join(tempfile.gettempdir(), "jay-battery.xml")
    rc, _ = _run(["powercfg", "/batteryreport", "/xml", "/output", out], timeout=30)
    try:
        text = open(out, encoding="utf-8", errors="replace").read()
        design = re.search(r"<DesignCapacity>(\d+)</DesignCapacity>", text)
        full = re.search(r"<FullChargeCapacity>(\d+)</FullChargeCapacity>", text)
        cyc = re.search(r"<CycleCount>(\d+)</CycleCount>", text)
        res = {}
        if design and full and int(design.group(1)):
            res["battery_health"] = round(100.0 * int(full.group(1)) / int(design.group(1)), 1)
        if cyc:
            res["battery_cycles"] = int(cyc.group(1))
        return res
    except OSError:
        return {}


# ── Windows events ───────────────────────────────────────────────────────────
def classify(log, provider, eid, level, msg):
    """-> (kind, severity, title) or None to skip."""
    p = (provider or "").lower()
    first = (msg or "").strip().splitlines()[0][:160] if msg else ""
    if "kernel-power" in p and eid == 41:
        return "unexpected_shutdown", "critical", "Unexpected shutdown (crash, freeze or power loss)"
    if eid == 6008 and "eventlog" in p:
        return "unexpected_shutdown", "critical", "The previous shutdown was unexpected"
    if eid == 1001 and ("wer-systemerrorreporting" in p or "bugcheck" in p):
        code = re.search(r"0x[0-9a-fA-F]{8}", msg or "")
        return "bsod", "critical", f"Blue screen (bugcheck {code.group(0) if code else 'unknown'})"
    if "whea" in p:
        return "hardware_error", "critical", f"Hardware error reported (WHEA {eid})"
    if p in ("disk", "ntfs", "stornvme", "storahci", "iastora", "volmgr") or (p == "microsoft-windows-ntfs"):
        return "disk_error", "critical" if level <= 2 else "warning", f"Disk/filesystem problem ({provider} {eid})"
    if p == "application error" and eid == 1000:
        app = re.search(r"Faulting application name: ([^,\s]+)", msg or "")
        return "app_crash", "error", f"{app.group(1) if app else 'An app'} crashed"
    if p == "application hang" and eid == 1002:
        app = re.search(r"The program ([^\s]+)", msg or "")
        return "app_hang", "warning", f"{app.group(1) if app else 'An app'} stopped responding"
    if level == 1:
        return "log_error", "critical", f"{provider}: {first}"
    if level == 2:
        return "log_error", "error", f"{provider}: {first}"
    return None


def parse_events(xml_text, log):
    """wevtutil RenderedXml output -> [dict]"""
    if not xml_text.strip():
        return []
    try:
        root = ET.fromstring("<root>" + re.sub(r"<\?xml[^>]*\?>", "", xml_text) + "</root>")
    except ET.ParseError:
        return []
    out = []
    for ev in root.findall("e:Event", NS):
        sysn = ev.find("e:System", NS)
        if sysn is None:
            continue
        prov = sysn.find("e:Provider", NS)
        tc = sysn.find("e:TimeCreated", NS)
        try:
            eid = int((sysn.findtext("e:EventID", "0", NS) or "0").strip())
            level = int((sysn.findtext("e:Level", "4", NS) or "4").strip())
            rid = int((sysn.findtext("e:EventRecordID", "0", NS) or "0").strip())
        except ValueError:
            continue
        ts = time.time()
        if tc is not None and tc.get("SystemTime"):
            from datetime import datetime, timezone
            s = tc.get("SystemTime")[:26].rstrip("Z")
            try:
                ts = datetime.fromisoformat(s).replace(tzinfo=timezone.utc).timestamp()
            except ValueError:
                pass
        msg = ev.findtext("e:RenderingInfo/e:Message", "", NS) or ""
        out.append({"log": log, "rid": rid, "provider": prov.get("Name") if prov is not None else "?",
                    "eid": eid, "level": level, "ts": ts, "msg": msg})
    return out


class WinEvents:
    def __init__(self, name, emit, state_path):
        self.name, self.emit, self.path = name, emit, state_path
        try:
            self.state = json.load(open(state_path))
        except (OSError, ValueError):
            self.state = {}

    def _save(self):
        try:
            json.dump(self.state, open(self.path, "w"))
        except OSError:
            pass

    def start(self):
        if not psutil:
            return
        boot = int(psutil.boot_time())
        if self.state.get("boot") and abs(boot - self.state["boot"]) > 60:
            self.emit("boot", "info", "Started up", "", boot)
        self.state["boot"] = boot
        self._save()

    def check(self):
        if not WIN:
            return
        for log in ("System", "Application"):
            last = int(self.state.get(f"rid:{log}", 0))
            window = 600000 if last else 3600000                 # first run looks back an hour
            q = f"*[System[(Level=1 or Level=2) and TimeCreated[timediff(@SystemTime) <= {window}]]]"
            if log == "System":                                 # these two are Level 1/4, ask for them by ID too
                q = (f"*[System[(Level=1 or Level=2 or EventID=41 or EventID=6008 or EventID=1001) and "
                     f"TimeCreated[timediff(@SystemTime) <= {window}]]]")
            rc, out = _run(["wevtutil", "qe", log, f"/q:{q}", "/f:RenderedXml", "/c:60", "/rd:true"], timeout=30)
            evs = [e for e in parse_events(out, log) if e["rid"] > last]
            if evs:
                self.state[f"rid:{log}"] = max(e["rid"] for e in evs)
            groups = {}
            for e in sorted(evs, key=lambda e: e["ts"]):
                c = classify(log, e["provider"], e["eid"], e["level"], e["msg"])
                if not c:
                    continue
                g = groups.setdefault((c[0], c[2]), {"c": c, "ts": e["ts"], "n": 0, "msg": e["msg"]})
                g["n"] += 1
            for g in list(groups.values())[:20]:
                kind, sev, title = g["c"]
                self.emit(kind, sev, title + (f" (x{g['n']})" if g["n"] > 1 else ""), g["msg"][:2000], g["ts"])
        self._save()
