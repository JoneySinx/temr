def _u32le(buf, pos):
    return int.from_bytes(buf[pos : pos + 4], "little")


def _avi_walk(buf, start, end, parent):
    w = h = 0
    dur = None
    strl_vids = False
    pos = start
    while pos + 8 <= end:
        cid = bytes(buf[pos : pos + 4])
        try:
            size = _u32le(buf, pos + 4)
        except Exception:
            break
        ds = pos + 8
        de = min(ds + size, end)
        nxt = de + (size & 1)
        if nxt <= pos or size < 0:
            break
        if cid == b"LIST" and de - ds >= 4:
            lt = bytes(buf[ds : ds + 4])
            if parent == "root" and lt == b"hdrl":
                rw, rh, rd = _avi_walk(buf, ds + 4, de, "hdrl")
            elif parent == "hdrl" and lt == b"strl":
                rw, rh, rd = _avi_walk(buf, ds + 4, de, "strl")
            else:
                rw, rh, rd = 0, 0, None
            if rw and rh and not (w and h):
                w, h = rw, rh
            if rd and dur is None:
                dur = rd
        elif cid == b"avih" and parent in ("hdrl", "root") and de - ds >= 20:
            mspf = _u32le(buf, ds)
            frames = _u32le(buf, ds + 16)
            if mspf > 0 and frames > 0:
                dur = frames * mspf / 1e6
        elif cid == b"strh" and parent == "strl" and de - ds >= 4:
            strl_vids = bytes(buf[ds : ds + 4]) == b"vids"
        elif cid == b"strf" and parent == "strl" and strl_vids and de - ds >= 12:
            try:
                ww = int.from_bytes(buf[ds + 4 : ds + 8], "little", signed=True)
                hh = int.from_bytes(buf[ds + 8 : ds + 12], "little", signed=True)
            except Exception:
                ww = hh = 0
            if ww and hh:
                w, h = abs(ww), abs(hh)
        pos = min(nxt, end)
    return (w, h, dur)


def parse_avi(data):
    try:
        end = len(data)
        if end < 32 or bytes(data[0:4]) != b"RIFF" or bytes(data[8:12]) != b"AVI ":
            return (0, 0, None)
        riff_size = _u32le(data, 4)
        list_end = min(12 + riff_size, end)
        return _avi_walk(data, 12, list_end, "root")
    except Exception:
        pass
    return (0, 0, None)
