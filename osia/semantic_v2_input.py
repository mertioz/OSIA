"""Narrow V2 input-delivery receipts; never application/goal success evidence.

The only Windows effect boundary is _send_events. Tests intercept that boundary,
not capture, focus state, semantic observations, or permission/ActionTruth.
"""
from dataclasses import dataclass
import ctypes
import hashlib
import sys


@dataclass(frozen=True)
class InputDelivery:
    attempt_id: str
    frame_id: str
    operation: str
    payload_hash: str
    requested: int
    delivered: int

    @property
    def complete(self):
        return self.requested > 0 and self.requested == self.delivered


def _send_events(events):
    """Irreducible OS boundary; accepted event count is an input-only receipt."""
    if sys.platform != "win32":
        raise RuntimeError("exact_input_delivery_receipt_unavailable")
    class Mouse(ctypes.Structure):
        _fields_ = [("dx", ctypes.c_int32), ("dy", ctypes.c_int32), ("data", ctypes.c_uint32),
                    ("flags", ctypes.c_uint32), ("time", ctypes.c_uint32), ("extra", ctypes.c_size_t)]
    class Key(ctypes.Structure):
        _fields_ = [("vk", ctypes.c_uint16), ("scan", ctypes.c_uint16), ("flags", ctypes.c_uint32),
                    ("time", ctypes.c_uint32), ("extra", ctypes.c_size_t)]
    class Value(ctypes.Union):
        _fields_ = [("mouse", Mouse), ("key", Key)]
    class Input(ctypes.Structure):
        _fields_ = [("type", ctypes.c_uint32), ("value", Value)]
    data = (Input * len(events))()
    for i, event in enumerate(events):
        if event[0] == "mouse":
            data[i].type = 0
            data[i].value.mouse = Mouse(*event[1:], 0, 0)
        else:
            data[i].type = 1
            data[i].value.key = Key(*event[1:], 0, 0)
    function = ctypes.windll.user32.SendInput
    function.argtypes = (ctypes.c_uint32, ctypes.POINTER(Input), ctypes.c_int)
    function.restype = ctypes.c_uint32
    return int(function(len(data), data, ctypes.sizeof(Input)))


def _move_event(point):
    if sys.platform != "win32":
        raise RuntimeError("exact_input_delivery_receipt_unavailable")
    get = ctypes.windll.user32.GetSystemMetrics
    left, top, width, height = (get(i) for i in (76, 77, 78, 79))
    if not width > 1 or not height > 1 or not left <= point[0] < left+width or not top <= point[1] < top+height:
        raise ValueError("input_point_outside_virtual_desktop")
    x = round((point[0]-left) * 65535 / (width-1))
    y = round((point[1]-top) * 65535 / (height-1))
    return ("mouse", x, y, 0, 0x8000 | 0x4000 | 0x0001)


class SemanticInputDispatcher:
    def __init__(self, computer):
        self.computer = computer
        self.receipts = {}

    def dispatch(self, action, point):
        from osia.tool_attempts import current_tool_attempt_id
        ref = current_tool_attempt_id()
        if not ref:
            return "ERROR: input_attempt_binding_required"
        frame = self.computer.frame(action.frame_id)
        if frame is None:
            return "ERROR: input_frame_missing"
        events = []
        if action.kind in {"click", "double_click"}:
            events = [_move_event(point)]
            events += [("mouse", 0, 0, 0, 0x0002), ("mouse", 0, 0, 0, 0x0004)] * (2 if action.kind == "double_click" else 1)
        elif action.kind == "type":
            if not action.text or len(action.text) > 4096:
                return "ERROR: bounded_input_text_required"
            data = action.text.encode("utf-16-le")
            for i in range(0, len(data), 2):
                code = int.from_bytes(data[i:i+2], "little")
                events += [("key", 0, code, 0x0004), ("key", 0, code, 0x0004 | 0x0002)]
        elif action.kind == "keypress" and action.key.casefold() == "enter":
            events = [("key", 0x0D, 0, 0), ("key", 0x0D, 0, 0x0002)]
        elif action.kind == "keypress" and action.key.casefold() == "select_all":
            events = [("key", 0x11, 0, 0), ("key", 0x41, 0, 0),
                      ("key", 0x41, 0, 0x0002), ("key", 0x11, 0, 0x0002)]
        elif action.kind == "scroll":
            point = frame.map_image_point_to_screen(action.x, action.y)
            data = action.amount * 120 * (-1 if action.direction in {"down", "left"} else 1)
            flag = 0x1000 if action.direction in {"left", "right"} else 0x0800
            events = [_move_event(point), ("mouse", 0, 0, data & 0xFFFFFFFF, flag)]
        else:
            return "ERROR: unsupported_bound_input_primitive"
        delivered = _send_events(tuple(events))
        receipt = InputDelivery(ref, frame.frame_id, action.kind,
            hashlib.sha256(repr(action.safe_arguments()).encode()).hexdigest(), len(events), delivered)
        self.receipts[ref] = receipt
        return "input events delivered; application outcome unverified" if receipt.complete else "ERROR: input delivery incomplete"

    def delivered(self, result, action, frame):
        receipt = self.receipts.get(result.get("attempt_id"))
        return bool(receipt and receipt.complete and receipt.frame_id == frame.frame_id
                    and receipt.operation == action.kind
                    and receipt.payload_hash == hashlib.sha256(repr(action.safe_arguments()).encode()).hexdigest())
