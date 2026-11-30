"""Next draw odds from the current confirmed remaining counts."""
import math


def remaining_groups(rows, name_of):
    """Merge alternate art IDs with the same displayed card name."""
    groups = {}
    for row in rows:
        try:
            cid, count = int(row[0]), int(row[2])
        except (ValueError, TypeError, IndexError, OverflowError):
            continue
        if count <= 0:
            continue
        name = name_of(cid)
        key = name if name else cid
        if key in groups:
            groups[key][1] += count
        else:
            groups[key] = [cid, count]
    return [(cid, count) for cid, count in groups.values()]


def probability_text(count, remaining):
    """No estimate when the denominator is absent or the counts conflict."""
    try:
        if isinstance(count, bool) or isinstance(remaining, bool):
            return "—"
        count, remaining = int(count), int(remaining)
    except (ValueError, TypeError, OverflowError):
        return "—"
    if remaining <= 0 or not 0 <= count <= remaining:
        return "—"
    percent = count * 100 / remaining
    if math.isclose(percent, round(percent), abs_tol=1e-9):
        return "%d%%" % round(percent)
    return "%.1f%%" % percent


def at_least_one(hits, remaining, draws):
    """Without replacement. Return None when the estimate lacks valid counts."""
    if not all(type(value) is int for value in (hits, remaining, draws)):
        return None
    if not 0 <= hits <= remaining or not 0 <= draws <= remaining or not remaining:
        return None
    return 1 - math.comb(remaining - hits, draws) / math.comb(remaining, draws)
