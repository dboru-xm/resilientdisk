"""盘符漂移自动纠正（V1.1.0）。

现场问题：USB 设备拔插后，Windows 极大概率重新分配盘符（E: → F:）。旧的
``resume`` / 自动重连只认扫描记录里的原路径 ``\\\\.\\E:``，于是报
``FileNotFoundError`` 或 15 秒探测超时，用户必须手工找到新盘符再重来。

本模块在“原盘符打不开”时，按设备身份去当前系统里重新定位：

1. ``device_bindings.disk_instance``（健康插入时捕获的物理磁盘 PNPDeviceID，
   通常包含 USB 序列号段）——最可靠；
2. ``device_bindings.usb_instance``（UASP 的 ``SCSI\\Disk`` 场景下磁盘节点会变，
   但 USB 父设备不变）；
3. 卷序列号（``GetVolumeInformation`` 的 serial，V1.1.0 起随绑定保存）；
4. ``卷标 + 文件系统 + 容量`` 唯一匹配（最后兜底）。

匹配只接受**唯一命中**；多个候选或零命中时一律拒绝自动纠正，交回人工确认，
绝不按“字母顺序”猜设备（猜错会把别的盘当成源设备扫描）。
"""

from __future__ import annotations

from dataclasses import dataclass, field
from typing import Callable

from . import reset, winio
from .store import row_dict, row_get


@dataclass
class VolumeIdentity:
    """当前系统中一个卷的身份信息（用于和数据库绑定做匹配）。"""

    letter: str
    path: str
    disk_instance: str = ""
    usb_instance: str = ""
    label: str = ""
    filesystem: str = ""
    total_bytes: int = 0
    serial: int = 0

    def describe(self) -> str:
        parts = [f"{self.letter}:"]
        if self.disk_instance:
            parts.append(self.disk_instance)
        if self.total_bytes:
            parts.append(f"{self.total_bytes} B")
        return " ".join(parts)


@dataclass
class RemapResult:
    """一次盘符纠正的结果。"""

    found: bool = False
    letter: str = ""
    path: str = ""
    method: str = "none"
    old_letter: str = ""
    reason: str = ""
    candidates: list[str] = field(default_factory=list)

    def describe(self) -> str:
        if self.found:
            return (
                f"盘符漂移已纠正：{self.old_letter or '?'}: → {self.letter}:"
                f"（匹配方式 {self.method}）"
            )
        return f"未能自动纠正盘符：{self.reason or '未找到匹配设备'}"


def volume_identities(
    volumes: list[dict] | None = None,
    inspector: Callable[[str], dict] | None = None,
) -> list[VolumeIdentity]:
    """枚举当前系统中的卷身份；``volumes`` / ``inspector`` 可注入（测试用）。"""
    if volumes is None:
        try:
            volumes = winio.list_volumes()
        except Exception:
            volumes = []
    inspect = inspector or reset.disk_instance_for_volume
    identities: list[VolumeIdentity] = []
    for volume in volumes:
        letter = str(volume.get("letter") or "").upper()
        if not letter:
            continue
        path = str(volume.get("path") or f"\\\\.\\{letter}:")
        identity = VolumeIdentity(
            letter=letter,
            path=path,
            label=str(volume.get("label") or ""),
            filesystem=str(volume.get("filesystem") or ""),
            total_bytes=int(volume.get("total_bytes") or 0),
            serial=int(volume.get("serial") or 0),
        )
        try:
            info = dict(inspect(path) or {})
        except Exception:
            info = {}
        identity.disk_instance = str(info.get("disk_instance") or "")
        identity.usb_instance = str(info.get("usb_instance") or "")
        identities.append(identity)
    return identities


def _norm(value: str | None) -> str:
    return str(value or "").strip().upper()


def find_match(
    binding: dict,
    identities: list[VolumeIdentity],
    old_letter: str = "",
) -> RemapResult:
    """在候选卷里按身份匹配目标设备。

    匹配顺序固定；同一优先级出现多个候选视为歧义，直接拒绝。
    """
    old = _norm(old_letter)
    candidates = [item for item in identities if item.letter and item.letter != old]
    result = RemapResult(old_letter=old[:1] if old else "")

    disk_instance = _norm(binding.get("disk_instance"))
    usb_instance = _norm(binding.get("usb_instance"))
    serial = int(binding.get("volume_serial") or 0)
    label = str(binding.get("label") or "")
    filesystem = _norm(binding.get("filesystem"))
    total_bytes = int(binding.get("total_bytes") or 0)

    tiers: list[tuple[str, list[VolumeIdentity]]] = []
    if disk_instance:
        tiers.append(
            ("disk_instance", [i for i in candidates if _norm(i.disk_instance) == disk_instance])
        )
    if usb_instance:
        tiers.append(
            ("usb_instance", [i for i in candidates if _norm(i.usb_instance) == usb_instance])
        )
    if serial:
        tiers.append(("volume_serial", [i for i in candidates if int(i.serial) == serial]))
    if label or filesystem or total_bytes:
        tiers.append(
            (
                "volume_signature",
                [
                    i
                    for i in candidates
                    if (not label or i.label == label)
                    and (not filesystem or _norm(i.filesystem) == filesystem)
                    and (not total_bytes or int(i.total_bytes) == total_bytes)
                ],
            )
        )

    for method, matches in tiers:
        if len(matches) == 1:
            hit = matches[0]
            result.found = True
            result.letter = hit.letter
            result.path = hit.path
            result.method = method
            return result
        if len(matches) > 1:
            result.reason = (
                f"{method} 命中 {len(matches)} 个候选卷"
                f"（{', '.join(item.letter + ':' for item in matches)}），拒绝自动纠正"
            )
            result.candidates = [item.letter for item in matches]
            return result

    if not candidates:
        result.reason = "当前系统里没有其他可用卷"
    elif not (disk_instance or usb_instance or serial or label or filesystem or total_bytes):
        result.reason = "数据库里没有可用的设备身份信息（建议先运行 bind 捕获 InstanceID）"
    else:
        result.reason = "当前系统中没有与记录匹配的设备（设备可能尚未重新枚举）"
    return result


def resolve(
    store,
    target: str,
    *,
    identities: list[VolumeIdentity] | None = None,
) -> RemapResult:
    """按原目标路径 ``\\\\.\\E:`` 查数据库绑定，并在当前系统中重新定位。"""
    old_letter = reset.volume_letter(target)
    if not old_letter:
        return RemapResult(old_letter="", reason="目标不是卷路径（镜像/物理磁盘不支持盘符纠正）")
    binding = None
    if store is not None:
        try:
            binding = row_dict(store.get_device_binding(old_letter))
        except Exception:
            binding = None
    if not binding:
        return RemapResult(
            old_letter=old_letter,
            reason=f"没有 {old_letter}: 的设备绑定记录（建议先运行 bind 捕获 InstanceID）",
        )
    pool = identities if identities is not None else volume_identities()
    return find_match(binding, pool, old_letter=old_letter)


def apply_to_scan(store, scan_id: int, result: RemapResult) -> str:
    """把纠正后的路径写回扫描记录（``scans.target`` + ``config_json.raw_target``）。"""
    if not result.found:
        return ""
    store.update_scan(int(scan_id), target=result.path)
    try:
        store.update_config(int(scan_id), raw_target=result.path)
    except Exception:
        pass
    return result.path


def describe_binding(binding: dict) -> str:
    """调试/日志用：一行展示绑定里可用于匹配的字段。"""
    binding = row_dict(binding)
    return (
        f"disk={row_get(binding, 'disk_instance') or '-'}"
        f" usb={row_get(binding, 'usb_instance') or '-'}"
        f" serial={row_get(binding, 'volume_serial') or 0}"
        f" label={row_get(binding, 'label') or '-'}"
        f" size={row_get(binding, 'total_bytes') or 0}"
    )
