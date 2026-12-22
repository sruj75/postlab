"""Host-side guards (SPEC-engine: Loading, Limits, Listening address) and facts about this Mac.

macOS facts come from system calls through ctypes (sysctl, getifaddrs, IOKit), so asking
for them is cheap and never runs another program.
"""

from __future__ import annotations

import ctypes
import ctypes.util
import functools
import ipaddress
import platform
import re
from collections.abc import Callable
from dataclasses import dataclass, field
from pathlib import Path

from postlab.engine.errors import APIError

MEMORY_FACTOR = 1.5  # estimated peak memory = weights size × this
DEFAULT_CAP_FRACTION = 0.75
TAILSCALE_NET = ipaddress.ip_network("100.64.0.0/10")
_MODEL = re.compile(r"mlx-community/([\w.-]+)", re.ASCII)
_GIB = 2**30
# Hosts that take jobs on battery (no --only-on-power) refuse new ones below 40%. Host mode
# stops a running job at 30%, so a new job doesn't start only to stop minutes later.
START_FROM_PERCENT = 40


# --- facts about this Mac ---


_libc = ctypes.CDLL(ctypes.util.find_library("c"), use_errno=True)


def _sysctl(name: str) -> bytes:
    size = ctypes.c_size_t(0)
    if _libc.sysctlbyname(name.encode(), None, ctypes.byref(size), None, 0) != 0:
        raise OSError(ctypes.get_errno(), f"sysctl {name}")
    buf = ctypes.create_string_buffer(size.value)
    if _libc.sysctlbyname(name.encode(), buf, ctypes.byref(size), None, 0) != 0:
        raise OSError(ctypes.get_errno(), f"sysctl {name}")
    return buf.raw[: size.value]


def host_info() -> dict:
    return {
        "chip": _sysctl("machdep.cpu.brand_string").rstrip(b"\0").decode(),
        "memory_gb": int.from_bytes(_sysctl("hw.memsize"), "little") / _GIB,
        "macos": platform.mac_ver()[0],
    }


def default_max_model_gb() -> float:
    return host_info()["memory_gb"] * DEFAULT_CAP_FRACTION


_UTF8 = 0x08000100
_CF_SINT32 = 3  # kCFNumberSInt32Type


@functools.cache
def _power_libs() -> tuple[ctypes.CDLL, ctypes.CDLL]:
    iokit = ctypes.CDLL("/System/Library/Frameworks/IOKit.framework/IOKit")
    cf = ctypes.CDLL("/System/Library/Frameworks/CoreFoundation.framework/CoreFoundation")
    vp = ctypes.c_void_p
    iokit.IOPSCopyPowerSourcesInfo.restype = vp
    iokit.IOPSGetProvidingPowerSourceType.argtypes = [vp]
    iokit.IOPSGetProvidingPowerSourceType.restype = vp
    iokit.IOPSCopyPowerSourcesList.argtypes = [vp]
    iokit.IOPSCopyPowerSourcesList.restype = vp
    iokit.IOPSGetPowerSourceDescription.argtypes = [vp, vp]
    iokit.IOPSGetPowerSourceDescription.restype = vp
    cf.CFStringGetCString.argtypes = [vp, ctypes.c_char_p, ctypes.c_long, ctypes.c_uint32]
    cf.CFStringGetCString.restype = ctypes.c_bool
    cf.CFStringCreateWithCString.argtypes = [vp, ctypes.c_char_p, ctypes.c_uint32]
    cf.CFStringCreateWithCString.restype = vp
    cf.CFArrayGetCount.argtypes = [vp]
    cf.CFArrayGetCount.restype = ctypes.c_long
    cf.CFArrayGetValueAtIndex.argtypes = [vp, ctypes.c_long]
    cf.CFArrayGetValueAtIndex.restype = vp
    cf.CFDictionaryGetValue.argtypes = [vp, vp]
    cf.CFDictionaryGetValue.restype = vp
    cf.CFNumberGetValue.argtypes = [vp, ctypes.c_long, vp]
    cf.CFNumberGetValue.restype = ctypes.c_bool
    cf.CFRelease.argtypes = [vp]
    return iokit, cf


def _cf_string(cf: ctypes.CDLL, ref: int | None) -> bytes | None:
    buf = ctypes.create_string_buffer(64)
    if not ref or not cf.CFStringGetCString(ref, buf, len(buf), _UTF8):
        return None
    return buf.value


def _cf_value(cf: ctypes.CDLL, dictionary: int, key: bytes) -> int | None:
    name = cf.CFStringCreateWithCString(None, key, _UTF8)
    if not name:
        return None
    try:
        return cf.CFDictionaryGetValue(dictionary, name)  # owned by the dictionary
    finally:
        cf.CFRelease(name)


def _cf_int(cf: ctypes.CDLL, ref: int | None) -> int | None:
    out = ctypes.c_int32()
    if not ref or not cf.CFNumberGetValue(ref, _CF_SINT32, ctypes.byref(out)):
        return None
    return out.value


def on_battery() -> bool:
    """True when the Mac runs on battery (IOKit's providing power source)."""
    iokit, cf = _power_libs()
    blob = iokit.IOPSCopyPowerSourcesInfo()
    if not blob:
        return False
    try:
        source = iokit.IOPSGetProvidingPowerSourceType(blob)  # owned by blob ("Get" rule)
        return _cf_string(cf, source) == b"Battery Power"
    finally:
        cf.CFRelease(blob)


def battery_percent() -> int | None:
    """The internal battery's charge in percent; None on a Mac without one."""
    iokit, cf = _power_libs()
    blob = iokit.IOPSCopyPowerSourcesInfo()
    if not blob:
        return None
    try:
        sources = iokit.IOPSCopyPowerSourcesList(blob)
        if not sources:
            return None
        try:
            for i in range(cf.CFArrayGetCount(sources)):
                desc = iokit.IOPSGetPowerSourceDescription(
                    blob, cf.CFArrayGetValueAtIndex(sources, i)
                )
                if not desc or _cf_string(cf, _cf_value(cf, desc, b"Type")) != b"InternalBattery":
                    continue
                now = _cf_int(cf, _cf_value(cf, desc, b"Current Capacity"))
                full = _cf_int(cf, _cf_value(cf, desc, b"Max Capacity"))
                return round(now * 100 / full) if now is not None and full else None
            return None
        finally:
            cf.CFRelease(sources)
    finally:
        cf.CFRelease(blob)


# --- network interfaces ---


class _SockAddr(ctypes.Structure):
    _fields_ = [("sa_len", ctypes.c_uint8), ("sa_family", ctypes.c_uint8)]


class _SockAddrIn(ctypes.Structure):
    _fields_ = [
        ("sin_len", ctypes.c_uint8),
        ("sin_family", ctypes.c_uint8),
        ("sin_port", ctypes.c_uint16),
        ("sin_addr", ctypes.c_uint8 * 4),
    ]


class _IfAddrs(ctypes.Structure):
    pass


_IfAddrs._fields_ = [
    ("ifa_next", ctypes.POINTER(_IfAddrs)),
    ("ifa_name", ctypes.c_char_p),
    ("ifa_flags", ctypes.c_uint),
    ("ifa_addr", ctypes.POINTER(_SockAddr)),
]
_AF_INET = 2


def interface_addresses() -> list[str]:
    """IPv4 addresses of this Mac's interfaces (getifaddrs)."""
    head = ctypes.POINTER(_IfAddrs)()
    if _libc.getifaddrs(ctypes.byref(head)) != 0:
        raise OSError(ctypes.get_errno(), "getifaddrs")
    try:
        out, node = [], head
        while node:
            addr = node.contents.ifa_addr
            if addr and addr.contents.sa_family == _AF_INET:
                sin = ctypes.cast(addr, ctypes.POINTER(_SockAddrIn)).contents
                out.append(".".join(str(b) for b in sin.sin_addr))
            node = node.contents.ifa_next
        return out
    finally:
        _libc.freeifaddrs(head)


def tailscale_address(addresses: list[str]) -> str | None:
    for a in addresses:
        try:
            ip = ipaddress.ip_address(a)
        except ValueError:
            continue
        if ip.version == 4 and ip in TAILSCALE_NET:
            return a
    return None


def listen_addresses(addresses: list[str], bind_lan: bool) -> list[str]:
    """Localhost plus the Tailscale address; every interface only with ``--bind-lan``."""
    if bind_lan:
        return ["0.0.0.0"]
    ts = tailscale_address(addresses)
    return ["127.0.0.1"] + ([ts] if ts else [])


# --- models ---


def check_model(base_model: str) -> None:
    m = _MODEL.fullmatch(base_model)
    if m is None or not m[1].strip("."):
        raise APIError(
            422, "invalid_request", "base_model must be an mlx-community/<name> model in V1"
        )


def weights_bytes(folder: Path) -> int:
    return sum(p.stat().st_size for p in folder.glob("*.safetensors"))


def hf_model_bytes(base_model: str) -> int | None:
    """Size of the model's weights: from the local Hugging Face cache, else from the Hub."""
    from huggingface_hub import HfApi, snapshot_download
    from mlx_lm.utils import DEFAULT_ALLOW_PATTERNS

    try:
        path = snapshot_download(
            base_model, local_files_only=True, allow_patterns=DEFAULT_ALLOW_PATTERNS
        )
        return weights_bytes(Path(path)) or None
    except Exception:  # not cached yet: ask the Hub below
        pass
    try:
        info = HfApi().model_info(base_model, files_metadata=True)
    except Exception:  # offline or unknown: loading will report the real error
        return None
    sizes = [s.size or 0 for s in info.siblings or [] if s.rfilename.endswith(".safetensors")]
    return sum(sizes) or None


def _unknown_size(base_model: str) -> int | None:
    return None


def _no_battery() -> int | None:
    return None


@dataclass
class Guards:
    """What the engine enforces. The CLI turns on the real checks (see ``__main__``)."""

    max_model_gb: float = field(default_factory=default_max_model_gb)
    only_on_power: bool = False
    on_battery: Callable[[], bool] = on_battery
    battery_percent: Callable[[], int | None] = _no_battery
    model_bytes: Callable[[str], int | None] = _unknown_size

    def battery_low(self) -> bool:
        """Taking jobs on battery, but below START_FROM_PERCENT: new jobs are refused."""
        if self.only_on_power or not self.on_battery():
            return False
        percent = self.battery_percent()
        return percent is not None and percent < START_FROM_PERCENT

    def check_power(self) -> None:
        if self.only_on_power and self.on_battery():
            raise APIError(
                503, "on_battery", "This host is on battery and only takes jobs on power."
            )
        if self.battery_low():
            raise APIError(
                503,
                "low_battery",
                "This host's battery is low; it takes jobs again once it's charged.",
            )

    def check_memory(self, base_model: str) -> None:
        size = self.model_bytes(base_model)
        if size is None:
            return
        need = size * MEMORY_FACTOR / _GIB
        if need > self.max_model_gb:
            raise APIError(
                507,
                "insufficient_memory",
                f"{base_model} needs about {need:.1f} GB; this host allows "
                f"{self.max_model_gb:.1f} GB.",
            )
