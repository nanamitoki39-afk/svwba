"""Read only game UI cards explicitly marked as public opponent hand cards.

The game sets IsOpenOpponentHand only when creating an opponent card with
isDummy=False. Hidden cards are rejected before reading their card IDs.
No card-effect inference or opponent deck/hand scanning is used.
"""
import struct
from collections import Counter
from functools import lru_cache

import readonly_reader as memory

_FIELDS = {}


def class_name(handle, address):
    klass = memory.read_ptr(handle, address) if address else None
    name = memory.read_ptr(handle, klass + 16) if klass else None
    raw = memory.read_mem(handle, name, 96) if name else None
    return raw.split(b"\0", 1)[0].decode("ascii", errors="replace") if raw else ""


def instance_of(handle, address, expected):
    """Accept client-specific subclasses while retaining the expected owner role."""
    klass = memory.read_ptr(handle, address) if address else None
    seen = set()
    for _ in range(12):
        if not klass or klass in seen:
            break
        seen.add(klass)
        name_ptr = memory.read_ptr(handle, klass + 16)
        raw = memory.read_mem(handle, name_ptr, 96) if name_ptr else None
        if raw and raw.split(b"\0", 1)[0].decode("ascii", errors="replace") == expected:
            return True
        klass = memory.read_ptr(handle, klass + 88)
    return False


def fields_for(handle, klass):
    key = (handle, klass)
    if key in _FIELDS:
        return _FIELDS[key]
    fields, visited = {}, set()
    current = klass
    for _ in range(12):
        if not current or current in visited:
            break
        visited.add(current)
        table = memory.read_ptr(handle, current + 128)
        if table:
            for index in range(512):
                raw = memory.read_mem(handle, table + index * 32, 32)
                if not raw:
                    break
                name_ptr, _, owner, offset, _ = struct.unpack("<QQQii", raw)
                if owner != current:
                    break
                if not 16 <= offset < 65536:
                    continue
                name = memory.read_mem(handle, name_ptr, 128) if name_ptr else None
                if name:
                    name = name.split(b"\0", 1)[0].decode("ascii", errors="replace")
                    fields.setdefault(name, offset)
        current = memory.read_ptr(handle, current + 88)
    if fields:
        _FIELDS[key] = fields
    return fields


def member(handle, address, name):
    klass = memory.read_ptr(handle, address) if address else None
    offset = fields_for(handle, klass).get(name) if klass else None
    return address + offset if offset is not None else None


def _view_list_count(handle, owner, name, limit):
    slot = member(handle, owner, name)
    collection = memory.read_ptr(handle, slot) if slot else None
    count = memory.read_i32(handle, collection + 24) if collection else None
    if count is not None and 0 <= count <= limit and memory.read_ptr(handle, slot) == collection:
        return count
    return None


def read_public_plays(handle, player):
    if not instance_of(handle, player, "BattleStatePlayerMpo"):
        return None
    slot = member(handle, player, "<PlayedCardIds>k__BackingField")
    array = memory.read_ptr(handle, slot) if slot else None
    count = memory.read_i32(handle, array + 24) if array else None
    if count is None or not 0 <= count <= 512:
        return None
    raw = memory.read_mem(handle, array + 32, count * 8) if count else b""
    if raw is None or memory.read_ptr(handle, slot) != array or memory.read_i32(handle, array + 24) != count:
        return None
    cards = tuple(cid for cid, _ in struct.iter_unpack("<ii", raw))
    return cards if all(10000000 <= cid <= 99999999 for cid in cards) else None


def read_public_hand(handle, view, diagnostic=None):
    """Return current public instances, [] for none, None for an unstable UI."""
    def fail(reason):
        if diagnostic is not None:
            diagnostic["reason"] = reason
        return None
    if not handle or not instance_of(handle, view, "BattleView"):
        return fail("battle_view_unavailable")
    owner_slot = member(handle, view, "_oppoPlayer")
    owner = memory.read_ptr(handle, owner_slot) if owner_slot else None
    if not owner or not instance_of(handle, owner, "BattlePlayerViewOppo"):
        return fail("opponent_view_unavailable")
    list_slot = member(handle, owner, "_handCards")
    collection = memory.read_ptr(handle, list_slot) if list_slot else None
    if not collection:
        return fail("opponent_hand_list_unavailable")
    head = memory.read_mem(handle, collection, 32)
    if not head:
        return fail("opponent_hand_list_unreadable")
    array, count = struct.unpack_from("<Qi", head, 16)
    capacity = memory.read_i32(handle, array + 24) if array else None
    if not 0 <= count <= 10 or capacity is None or not count <= capacity <= 64:
        return fail("opponent_hand_list_unstable")
    slots = memory.read_mem(handle, array + 32, count * 8) if count else b""
    if slots is None:
        return fail("opponent_hand_slots_unreadable")
    ordered_views = tuple(card for (card,) in struct.iter_unpack("<Q", slots))
    if len(set(ordered_views)) != count:
        return fail("opponent_hand_list_unstable")
    instances, checks, public_views = {}, [], {}
    for card in ordered_views:
        if not card or not instance_of(handle, card, "HandCardView"):
            return fail("opponent_card_view_unavailable")
        public_slot = member(handle, card, "<IsOpenOpponentHand>k__BackingField")
        flag = memory.read_mem(handle, public_slot, 1) if public_slot else None
        if flag not in (b"\0", b"\1"):
            return fail("public_flag_unavailable")
        checks.append((public_slot, flag))
        if flag != b"\1":
            # Deliberately do not read an unknown opponent card's ID/UID.
            continue
        uid_slot = member(handle, card, "<UniqueId>k__BackingField")
        id_slot = member(handle, card, "<CardId>k__BackingField")
        uid = memory.read_i32(handle, uid_slot) if uid_slot else None
        cid = memory.read_i32(handle, id_slot) if id_slot else None
        if uid is None or uid <= 0 or cid is None or not 10000000 <= cid <= 99999999:
            return fail("public_card_unstable")
        if uid in instances and instances[uid] != cid:
            return fail("public_uid_conflict")
        instances[uid] = cid
        public_views[uid] = card
        checks.extend(((uid_slot, struct.pack("<i", uid)),
                       (id_slot, struct.pack("<i", cid))))
    if (head != memory.read_mem(handle, collection, 32)
            or (count and slots != memory.read_mem(handle, array + 32, count * 8))
            or owner != memory.read_ptr(handle, owner_slot)
            or collection != memory.read_ptr(handle, list_slot)):
        return fail("opponent_hand_changed_during_read")
    if any(expected != memory.read_mem(handle, address, len(expected))
           for address, expected in checks):
        return fail("public_card_changed_during_read")
    if diagnostic is not None:
        diagnostic["hand_count"] = len(ordered_views)
        diagnostic["return_count"] = _view_list_count(handle, owner, "_returnDeckRegisteredCards", 10)
        diagnostic["slots"] = ordered_views
        diagnostic["public_views"] = public_views
    return _card_entries(instances)


def read_snapshot(handle, view, observation=None):
    diagnostic = {}
    try:
        cards = read_public_hand(handle, view, diagnostic)
    except (OSError, ValueError, TypeError, struct.error) as exc:
        cards = None
        diagnostic["reason"] = type(exc).__name__
    snapshot = {"opponentHandCount": diagnostic.get("hand_count"),
                "opponentPublicHand": cards or [],
                "opponentPublicHandReady": cards is not None,
                "opponentPublicHandReason": diagnostic.get("reason") if cards is None else None}
    if observation is not None:
        observation.bind(view)
        observation.merge(snapshot, diagnostic.get("slots"), diagnostic.get("public_views"),
                          diagnostic.get("return_count"))
    return snapshot


class PublicHandObservation:
    """Remember public additions separately from the game's temporary hand artwork."""

    def __init__(self):
        self.clear()

    def clear(self, view=None):
        self.view = view
        self.added, self.uncertain, self.visible = {}, {}, {}
        self.used, self.seen = set(), set()
        self.open_add_sources = {}
        self.slots, self.public_views, self.carried = (), {}, {}
        self.return_count = self.uncertain_limit = 0
        self.public_plays = None

    def bind(self, view):
        if view and view != self.view:
            if self.view is None:
                self.view = view
            else:
                self.clear(view)

    def record(self, event):
        kind, sequence = event.get("kind"), event.get("sequence")
        if kind not in ("add", "play") or type(sequence) is not int or sequence < 0:
            return
        if kind == "add":
            cards = _instances(event.get("cards"))
            signature = tuple(sorted(cards.items()))
            animation = bool(event.get("animation"))
            key = kind, animation, sequence, signature
            if not cards or key in self.seen:
                return
            self.seen.add(key)
            previous = self.open_add_sources.get(signature)
            if previous is not None and previous != animation:
                return  # The battle log and the animation describe the same addition.
            self.open_add_sources[signature] = animation
            for uid, cid in cards.items():
                self.used.discard(uid)
                self.uncertain.pop(uid, None)
                self.added[uid] = cid
        else:
            uid = event.get("uid")
            key = kind, sequence, uid
            if type(uid) is int and uid > 0 and key not in self.seen:
                self.seen.add(key)
                self._played(uid, event.get("cardId"))

    def observe_plays(self, cards):
        if cards is None:
            return
        previous = self.public_plays
        self.public_plays = cards
        if previous is not None and cards[:len(previous)] == previous:
            for cid in cards[len(previous):]:
                self._played(None, cid)

    def _played(self, uid, cid):
        matched = uid if uid in self.uncertain else None
        known = uid in self.added or uid in self.visible or uid in self.carried
        if matched is None and not known and type(cid) is int and 10000000 <= cid <= 99999999:
            group = _card_group(cid)
            matched = next((key for key, value in self.uncertain.items() if _card_group(value) == group), None)
        if matched is not None:
            same_card = len({_card_group(value) for value in self.uncertain.values()}) == 1
            self.uncertain.pop(matched)
            if same_card:
                self.uncertain_limit = max(0, self.uncertain_limit - 1)
        if uid is not None:
            self.used.add(uid)
            for cards in (self.added, self.visible, self.carried):
                cards.pop(uid, None)

    def mark_return(self, count):
        self.uncertain.update({uid: value[0] for uid, value in self.carried.items()})
        self.uncertain.update(self.visible)
        self.uncertain.update(self.added)
        self.added.clear()
        self.carried.clear()
        self.uncertain_limit = min(len(self.uncertain), self.uncertain_limit + count)

    def _track_face_down(self, visible, slots, public_views):
        # The game's public-add animation takes the revealed views out and appends
        # dummy views in the same order. A dummy's address is used only as a local
        # continuity marker for a card whose identity was already public.
        by_view = {self.public_views[uid]: uid for uid in self.visible.keys() - visible.keys()
                   if uid in self.public_views and uid not in self.uncertain}
        removed = [ref for ref in self.slots if ref in by_view]
        retained = tuple(ref for ref in self.slots if ref not in by_view)
        fresh = tuple(ref for ref in slots if ref not in retained)
        if (not self.return_count and removed and len(self.slots) == len(slots) and slots == retained + fresh
                and len(removed) == len(fresh) and not set(fresh).intersection(public_views.values())):
            for ref, dummy in zip(removed, fresh):
                uid = by_view[ref]
                self.carried[uid] = self.visible[uid], dummy
        for uid, (_, ref) in tuple(self.carried.items()):
            if uid in visible or ref not in slots:
                self.carried.pop(uid)
                if uid not in visible:
                    self.added.pop(uid, None)
        self.slots, self.public_views = slots, public_views

    def merge(self, snapshot, slots=None, public_views=None, return_count=None):
        ready = snapshot.get("opponentPublicHandReady")
        if ready:
            visible = _instances(snapshot.get("opponentPublicHand"))
            visible = {uid: cid for uid, cid in visible.items() if uid not in self.used}
            if return_count is not None:
                if return_count > self.return_count:
                    self.mark_return(return_count - self.return_count)
                self.return_count = return_count
            if slots is not None:
                self._track_face_down(visible, slots, public_views)
            # A previously public card that leaves the display can become public again.
            for uid in visible.keys() - self.visible.keys():
                if not self.return_count:
                    self.uncertain.pop(uid, None)
            self.visible = visible
        confirmed = self.added | (self.visible if ready else {})
        if ready:
            confirmed.update({uid: value[0] for uid, value in self.carried.items()})
        limit = self.uncertain_limit = min(self.uncertain_limit, len(self.uncertain))
        confirmed = {uid: cid for uid, cid in confirmed.items() if uid not in self.uncertain}
        uncertain, per_group = {}, Counter()
        for uid, cid in sorted(self.uncertain.items()):
            group = _card_group(cid)
            if per_group[group] < limit:
                uncertain[uid] = cid
                per_group[group] += 1
            else:
                # Only the remainder of each name is guaranteed under a hidden return.
                confirmed[uid] = cid
        if not limit and self.uncertain:
            self.added.update(self.uncertain)
            self.uncertain.clear()
        snapshot["opponentPublicHand"] = _card_entries(confirmed)
        snapshot["opponentPublicHandUncertain"] = _card_entries(uncertain)
        snapshot["opponentPublicHandUncertainLimit"] = limit
        if confirmed:
            snapshot["opponentPublicHandReady"] = True
            snapshot["opponentPublicHandReason"] = None
        return snapshot


def _card_entries(instances):
    return [{"uid": uid, "cardId": cid} for uid, cid in sorted(instances.items())]


@lru_cache(maxsize=1024)
def _card_group(cid):
    from deck_reader import card_meta

    meta = card_meta(cid)
    return (meta["name"], meta.get("class"), meta.get("type")) if meta.get("name") else cid


def public_counts(snapshot):
    """Validate public instances before grouping; one UID is counted once."""
    if not snapshot.get("opponentPublicHandReady"):
        return {}
    return _instance_counts(snapshot.get("opponentPublicHand"))


def uncertain_counts(snapshot):
    return _instance_counts(snapshot.get("opponentPublicHandUncertain"))


def _instance_counts(cards):
    return dict(Counter(_instances(cards).values()))


def _instances(cards):
    instances = {}
    for card in cards or []:
        try:
            uid, cid = int(card["uid"]), int(card["cardId"])
        except (KeyError, ValueError, TypeError):
            continue
        if uid > 0 and 10000000 <= cid <= 99999999:
            instances[uid] = cid
    return instances
