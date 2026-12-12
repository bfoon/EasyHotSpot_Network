"""Content-defined chunking.  A file is cut where a rolling hash of the last 32 bytes hits a pattern, so the same
data gives the same pieces wherever it sits in a file: an insert at the start of a 2 GB file re-stores one piece,
not the file.  The hash is computed for a whole block at once with numpy (5 passes by doubling: the hash of 2k
bytes is the hash of k bytes plus the hash of the k before, shifted), which runs at several hundred MB/s."""
import numpy as np

_rng = np.random.RandomState(0x45485331)
GEAR = _rng.randint(0, 2 ** 32, size=256, dtype=np.uint64).astype(np.uint32)
MIN, AVG_BITS, MAX = 64 * 1024, 18, 1024 * 1024
BLOCK = 8 * 1024 * 1024


def candidates(buf, bits=AVG_BITS):
    """Positions p where a piece may end (piece = buf[..p])."""
    a = np.frombuffer(buf, dtype=np.uint8)
    h = GEAR[a]
    for k in (1, 2, 4, 8, 16):
        if len(h) > k:
            h[k:] += h[:-k] << np.uint32(k)
    return np.flatnonzero((h >> np.uint32(32 - bits)) == 0) + 1


def split(buf, final, mn=MIN, mx=MAX, bits=AVG_BITS):
    """Cut `buf` (which starts at a piece start).  Returns the end offsets; the rest stays for the next call."""
    n, cuts, start = len(buf), [], 0
    if n < mn and not final:
        return cuts
    cand = candidates(buf, bits) if n > mn else np.empty(0, dtype=np.int64)
    while n - start > mn:
        i = int(np.searchsorted(cand, start + mn))
        end = int(cand[i]) if i < len(cand) else 0
        if not end or end - start > mx:
            if n - start >= mx:
                end = start + mx
            elif final:
                break
            else:
                return cuts            # no natural end yet and less than the maximum: wait for more data
        cuts.append(end)
        start = end
    if final and start < n:
        cuts.append(n)
    return cuts


def chunks(fh, mn=MIN, mx=MAX, bits=AVG_BITS, block=BLOCK):
    """Yield the pieces of a file object (anything with read())."""
    pending = b""
    while True:
        data = fh.read(block)
        final = not data
        buf = pending + data if pending else data
        if not buf:
            return
        start = 0
        for end in split(buf, final, mn, mx, bits):
            yield buf[start:end]
            start = end
        pending = buf[start:]
        if final:
            return
