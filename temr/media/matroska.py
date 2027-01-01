import struct

_SEGMENT, _INFO, _TRACKS, _TRACK_ENTRY, _VIDEO = (
    0x18538067,
    0x1549A966,
    0x1654AE6B,
    0xAE,
    0xE0,
)
_MASTER_IDS = frozenset({_SEGMENT, _INFO, _TRACKS, _TRACK_ENTRY, _VIDEO})
_PIXEL_W, _PIXEL_H = 0xB0, 0xBA
_DISPLAY_W, _DISPLAY_H = 0x54B0, 0x54BA
_DURATION, _TIMECODESCALE = 0x4489, 0x2AD7B1


def _read_vint(buf, pos, end, for_id):
    if pos >= end:
        return None
    first = buf[pos]
    length = 1
    mask = 0x80
    while length <= 8 and not (first & mask):
        length += 1
        mask >>= 1
    if length > 8 or pos + length > end:
        return None
    if for_id:
        val = 0
        for k in range(length):
            val = (val << 8) | buf[pos + k]
    else:
        val = first & (mask - 1)
        for k in range(1, length):
            val = (val << 8) | buf[pos + k]
        if val == (1 << (7 * length)) - 1:
            val = -1
    return (val, length)


def _ebml_uint(buf):
    val = 0
    for b in bytes(buf):
        val = (val << 8) | b
    return val


def _ebml_float(buf):
    raw = bytes(buf)
    try:
        if len(raw) == 4:
            return struct.unpack(">f", raw)[0]
        if len(raw) == 8:
            return struct.unpack(">d", raw)[0]
    except Exception:
        pass
    return None


def _walk_ebml(buf, pos, end, st, depth=0):
    if depth > 8 or st.get("done"):
        return
    in_video = st.get("in_video", False)
    while pos < end:
        if st.get("done"):
            return
        r = _read_vint(buf, pos, end, True)
        if not r:
            return
        eid, ln = r
        pos += ln
        r = _read_vint(buf, pos, end, False)
        if not r:
            return
        size, ln2 = r
        pos += ln2
        elem_end = end if size < 0 else min(pos + size, end)
        if size == 0:
            continue
        if size >= 0 and elem_end <= pos:
            return
        if eid in _MASTER_IDS and size != 0:
            if eid == _VIDEO:
                if st.get("video_seen"):
                    pos = elem_end
                    if size < 0:
                        return
                    continue
                st["video_seen"] = True
                st["in_video"] = True
                _walk_ebml(buf, pos, elem_end, st, depth + 1)
                st["in_video"] = in_video
                st["video_done"] = True
                if st.get("dur") is not None:
                    st["done"] = True
                    return
            else:
                _walk_ebml(buf, pos, elem_end, st, depth + 1)
        else:
            _ebml_leaf(eid, buf, pos, elem_end, st, in_video)
        if size < 0:
            return
        pos = elem_end


def _ebml_leaf(eid, buf, start, end, st, in_video):
    ln = end - start
    if ln <= 0 or ln > 16:
        return
    try:
        if eid == _PIXEL_W and in_video and not st.get("pw"):
            st["pw"] = _ebml_uint(buf[start:end])
        elif eid == _PIXEL_H and in_video and not st.get("ph"):
            st["ph"] = _ebml_uint(buf[start:end])
        elif eid == _DISPLAY_W and in_video and not st.get("dw"):
            st["dw"] = _ebml_uint(buf[start:end])
        elif eid == _DISPLAY_H and in_video and not st.get("dh"):
            st["dh"] = _ebml_uint(buf[start:end])
        elif eid == _DURATION and st.get("dur") is None:
            st["dur"] = _ebml_float(buf[start:end])
        elif eid == _TIMECODESCALE and st.get("scale") is None:
            st["scale"] = _ebml_uint(buf[start:end]) or 1000000
    except Exception:
        pass
    if (
        st.get("video_done")
        and st.get("dur") is not None
        and st.get("scale") is not None
    ):
        st["done"] = True


def parse_mkv(data):
    try:
        end = len(data)
        if end < 16:
            return (0, 0, None)
        r = _read_vint(data, 0, end, True)
        if not r or r[0] != 0x1A45DFA3:
            return (0, 0, None)
        pos = r[1]
        r = _read_vint(data, pos, end, False)
        if not r or r[0] < 0:
            return (0, 0, None)
        pos += r[1] + r[0]
        while pos < end:
            r = _read_vint(data, pos, end, True)
            if not r:
                return (0, 0, None)
            eid, ln = r
            pos += ln
            r = _read_vint(data, pos, end, False)
            if not r:
                return (0, 0, None)
            size, ln2 = r
            pos += ln2
            if eid == _SEGMENT:
                seg_end = end if size < 0 else min(pos + size, end)
                st = {"scale": None, "dur": None}
                _walk_ebml(data, pos, seg_end, st)
                dw, dh = st.get("dw", 0), st.get("dh", 0)
                if dw and dh:
                    w, h = dw, dh
                else:
                    w, h = st.get("pw", 0), st.get("ph", 0)
                dur = None
                if st.get("dur"):
                    try:
                        dur = float(st["dur"]) * float(st.get("scale") or 1000000) / 1e9
                    except Exception:
                        dur = None
                return (w or 0, h or 0, dur)
            if size < 0:
                return (0, 0, None)
            if pos + size <= pos:
                return (0, 0, None)
            pos = min(pos + size, end)
    except Exception:
        pass
    return (0, 0, None)
