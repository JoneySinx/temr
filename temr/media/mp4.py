def _read_box(buf, pos, end):
    if pos + 8 > end:
        return None
    size = int.from_bytes(buf[pos : pos + 4], "big")
    typ = bytes(buf[pos + 4 : pos + 8])
    hdr = 8
    if size == 1:
        if pos + 16 > end:
            return None
        size = int.from_bytes(buf[pos + 8 : pos + 16], "big")
        hdr = 16
    elif size == 0:
        size = end - pos
    if typ == b"uuid":
        hdr += 16
        if pos + hdr > end:
            return None
    if size < hdr or size <= 0:
        return None
    payload_end = pos + size
    if payload_end > end:
        payload_end = end
    nxt = pos + size
    if nxt > end or nxt <= pos:
        nxt = end
    return (typ, pos + hdr, payload_end, nxt)


def _parse_tkhd(payload):
    ln = len(payload)
    if ln < 84:
        return (0, 0)
    ver = payload[0]
    off = 88 if ver == 1 else 76
    if ln < off + 8:
        return (0, 0)
    w = int(round(int.from_bytes(payload[off : off + 4], "big") / 65536))
    h = int(round(int.from_bytes(payload[off + 4 : off + 8], "big") / 65536))
    moff = off - 36
    try:
        a = int.from_bytes(payload[moff : moff + 4], "big", signed=True)
        b = int.from_bytes(payload[moff + 4 : moff + 8], "big", signed=True)
        c = int.from_bytes(payload[moff + 12 : moff + 16], "big", signed=True)
        d = int.from_bytes(payload[moff + 16 : moff + 20], "big", signed=True)
    except Exception:
        return (w, h)
    if a == 0 and d == 0 and b != 0 and c != 0:
        w, h = h, w
    return (w, h)


def _parse_mvhd(payload):
    ln = len(payload)
    if ln < 20:
        return None
    try:
        if payload[0] == 1:
            if ln < 32:
                return None
            timescale = int.from_bytes(payload[20:24], "big")
            duration = int.from_bytes(payload[24:32], "big")
        else:
            timescale = int.from_bytes(payload[12:16], "big")
            duration = int.from_bytes(payload[16:20], "big")
    except Exception:
        return None
    if timescale > 0 and duration > 0:
        return duration / timescale
    return None


def _hdlr_is_video(payload):
    return len(payload) >= 12 and bytes(payload[8:12]) == b"vide"


def _parse_trak(buf, start, end):
    tw = th = 0
    saw_hdlr = False
    is_video = False
    pos = start
    while pos + 8 <= end:
        box = _read_box(buf, pos, end)
        if not box:
            break
        typ, ps, pe, nxt = box
        if typ == b"tkhd":
            tw, th = _parse_tkhd(buf[ps:pe])
        elif typ == b"mdia":
            p2 = ps
            while p2 + 8 <= pe:
                b2 = _read_box(buf, p2, pe)
                if not b2:
                    break
                t2, s2, e2, n2 = b2
                if t2 == b"hdlr":
                    saw_hdlr = True
                    is_video = _hdlr_is_video(buf[s2:e2])
                    break
                p2 = n2
        pos = nxt
    if is_video or not saw_hdlr:
        return (tw, th)
    return (0, 0)


def _parse_moov_payload(buf, start, end):
    w = h = 0
    dur = None
    pos = start
    while pos + 8 <= end:
        box = _read_box(buf, pos, end)
        if not box:
            break
        typ, ps, pe, nxt = box
        if typ == b"mvhd" and dur is None:
            dur = _parse_mvhd(buf[ps:pe])
        elif typ == b"trak" and (w <= 0 or h <= 0):
            tw, th = _parse_trak(buf, ps, pe)
            if tw > 0 and th > 0:
                w, h = tw, th
        pos = nxt
    return (w, h, dur)


def parse_mp4(data):
    try:
        end = len(data)
        pos = 0
        while pos + 8 <= end:
            box = _read_box(data, pos, end)
            if not box:
                break
            typ, ps, pe, nxt = box
            if typ == b"moov":
                return _parse_moov_payload(data, ps, pe)
            pos = nxt
    except Exception:
        pass
    return (0, 0, None)


def parse_mp4_tail(tail):
    try:
        tail = bytes(tail)
        end = len(tail)
        if end < 64:
            return (0, 0, None)
        idx = 0
        while True:
            i = tail.find(b"moov", max(idx, 4))
            if i < 4:
                return (0, 0, None)
            size = int.from_bytes(tail[i - 4 : i], "big")
            if size == 1:
                if i + 12 > end:
                    idx = i + 4
                    continue
                size = int.from_bytes(tail[i + 4 : i + 12], "big")
                ps = i + 12
            else:
                ps = i + 4
            if size < 32:
                idx = i + 4
                continue
            pe = i - 4 + size
            if pe > end:
                pe = end
            if pe - ps < 24:
                idx = i + 4
                continue
            child = _read_box(tail, ps, pe)
            if not child or child[0] not in (
                b"mvhd",
                b"trak",
                b"udta",
                b"meta",
                b"iods",
            ):
                idx = i + 4
                continue
            w, h, dur = _parse_moov_payload(tail, ps, pe)
            if w > 0 and h > 0:
                return (w, h, dur)
            idx = i + 4
    except Exception:
        pass
    return (0, 0, None)
