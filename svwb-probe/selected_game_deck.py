"""Read the confirmed deck of the current normal-match preparation screen."""

import json
from pathlib import Path
import struct
import tempfile
import threading
import time

import opponent_public as layout
import readonly_reader as memory
import shadow_warchess_reader as processes


PRACTICE_MODE = 1002
PRACTICE_BATTLE_FORMAT = 2
LOCATION_CACHE = Path(__file__).resolve().parent / "logs" / "deck-location.json"
BATTLE_CACHE = LOCATION_CACHE.with_name("battle-location.json")
HANDOFF_CACHE = LOCATION_CACHE.with_name("deck-handoff.json")
_STATE_LOCK = threading.RLock()
_SAVE_RETRY_SEC = 1.0


class Unavailable(Exception):
    pass


class PresenterChanged(Exception):
    pass


def _selection_signature(deck):
    cards, name = deck.get("cards"), deck.get("name")
    if (not isinstance(name, str) or not name.strip() or not isinstance(cards, list)
            or len(cards) != 40
            or any(type(card) is not int or not 10_000_000 <= card < 1 << 30 for card in cards)):
        return None
    return name, tuple(sorted(cards)), deck.get("craft"), deck.get("format")


class Sample:
    def __init__(self, handle):
        self.handle = handle
        self.checks = {}

    def read(self, address, size):
        raw = self.checks.get((address, size))
        if raw is None:
            raw = memory.read_mem(self.handle, address, size)
            if raw is None:
                raise Unavailable
            self.checks[address, size] = raw
        return raw

    def member(self, obj, field, fmt="<Q"):
        address = layout.member(self.handle, obj, field)
        if address is None:
            raise Unavailable
        return struct.unpack(fmt, self.read(address, struct.calcsize(fmt)))[0]

    def expect(self, obj, name):
        if not obj:
            raise Unavailable
        klass = self.read_ptr(obj)
        expected = name.encode("ascii") + b"\0"
        if not klass or self.read(self.read_ptr(klass + 16), len(expected)) != expected:
            raise Unavailable
        return obj

    def text(self, obj):
        self.expect(obj, "String")
        size = struct.unpack("<i", self.read(obj + 16, 4))[0]
        if not 0 < size <= 120:
            raise Unavailable
        return self.read(obj + 20, size * 2).decode("utf-16-le")

    def lookup(self, obj, key):
        self.expect(obj, "Dictionary`2")
        entries = self.expect(self.member(obj, "_entries"), "Entry[]")
        count = self.member(obj, "_count", "<i")
        capacity = struct.unpack("<i", self.read(entries + 24, 4))[0]
        if not 1 <= count <= capacity <= 64:
            raise Unavailable
        slots = self.read(entries + 32, count * 24)
        matches = [value for hash_code, next_slot, entry_key, value in
                   struct.iter_unpack("<iii4xQ", slots)
                   if hash_code >= 0 and next_slot >= -1 and entry_key == key]
        if len(matches) != 1:
            raise Unavailable
        return matches[0]

    def cards(self, deck):
        collection = self.expect(self.member(deck, "CardList"), "List`1")
        array = self.expect(self.read_ptr(collection + 16), "DeckCardInfo[]")
        count = struct.unpack("<i", self.read(collection + 24, 4))[0]
        capacity = struct.unpack("<i", self.read(array + 24, 4))[0]
        if not 1 <= count <= min(capacity, 40) or capacity > 128:
            raise Unavailable
        out = []
        for (card,) in struct.iter_unpack("<Q", self.read(array + 32, count * 8)):
            self.expect(card, "DeckCardInfo")
            cid = self.member(card, "CardId", "<i")
            quantity = self.member(card, "NumberOfSheets", "<i")
            if not (10_000_000 <= cid <= 0x3FFFFFFF and 1 <= quantity <= 3):
                raise Unavailable
            out.extend([cid] * quantity)
        if len(out) != 40:
            raise Unavailable
        return out

    def read_ptr(self, address):
        return struct.unpack("<Q", self.read(address, 8))[0]

    def stable(self):
        return all(memory.read_mem(self.handle, a, n) == raw
                   for (a, n), raw in self.checks.items())


def _owner_view(sample, owner, practice=False):
    sample.expect(owner, "PracticeBattlePresenter" if practice else "RandomMatchPresenter")
    view = sample.expect(sample.member(owner, "_view"), "PracticeBattle" if practice else "RandomMatchView")
    helper = sample.expect(sample.member(owner, "TransitionHelper"), "HomeTransitionHelper")
    transition = sample.expect(sample.member(helper, "_presenter"), "HomeTransitionPresenter")
    current = sample.member(transition, "<CurrentHomeContent>k__BackingField")
    if (current != owner or not sample.member(owner, "m_CachedPtr") or
            not sample.member(view, "m_CachedPtr")):
        raise Unavailable
    return view, transition


def read_prepared(handle, owner, *, starting=False):
    sample = Sample(handle)
    try:
        view, home = _owner_view(sample, owner)
        model = sample.expect(sample.member(owner, "_model"), "RandomMatchModel")
        mode = sample.member(model, "<CurrentBattleType>k__BackingField", "<i")
        # RandomMatchModel.GetBattleFormat uses the selected ranked format or
        # the fixed starter format. MatchingModel may still hold the previous request.
        battle_format = sample.member(model, "_rankMatchFormat", "<i") if mode == 102 else 4
        format_data = sample.expect(sample.lookup(sample.member(model, "_formatData"), battle_format), "FormatData")
        deck = sample.expect(sample.lookup(sample.member(format_data, "<SelectedDeck>k__BackingField"), mode), "DeckInfo")
        deck_id = sample.member(deck, "DeckId", "<i")
        matching_now = bool(sample.member(view, "_isMatching", "<B"))
        if starting or matching_now:
            matching = sample.expect(sample.member(owner, "_matchingModel"), "MatchingModel")
            if (sample.member(matching, "<DeckId>k__BackingField", "<i") != deck_id or
                    sample.member(matching, "<BattleFormat>k__BackingField", "<i") != battle_format):
                return None
        name = sample.text(sample.member(deck, "DeckName"))
        button = sample.expect(sample.member(view, "_selectDeckButton"), "UIDeckButton")
        name_text = sample.expect(sample.member(button, "_nameText"), "Text")
        if sample.text(sample.member(name_text, "m_text")) != name:
            return None
        cards = sample.cards(deck)
        craft = sample.member(deck, "ClassId", "<i")
        format_id = sample.member(deck, "DeckFormatId", "<i")
        if sample.stable():
            return {"id": deck_id, "format": format_id, "mode": mode, "name": name,
                    "cards": cards, "craft": craft, "matching": matching_now, "home": home,
                    "battle_format": battle_format}
    except (Unavailable, UnicodeError, struct.error):
        return None


def read_deck_info(handle, address):
    """Read a Wizard2.Domain.DeckInfoData.DeckInfo object on its own.

    练习对战（PracticeBattleModel.GetSelectedMyDeck）返回的就是这个对象；
    这里不依赖 RandomMatchPresenter，直接按 40 张卡校验。
    """
    if (not handle or type(address) is not int
            or not 0x10000 <= address < (1 << 47) or address % 8):
        return None
    sample = Sample(handle)
    try:
        sample.expect(address, "DeckInfo")
        name = sample.text(sample.member(address, "DeckName"))
        cards = sample.cards(address)
        craft = sample.member(address, "ClassId", "<i")
        format_id = sample.member(address, "DeckFormatId", "<i")
        deck_id = sample.member(address, "DeckId", "<i")
        if not name.strip() or len(cards) != 40 or not sample.stable():
            return None
        return {"id": deck_id, "format": format_id, "name": name, "cards": cards, "craft": craft}
    except (Unavailable, UnicodeError, struct.error):
        return None


def read_practice_prepared(handle, owner):
    """Match the selected own deck label to the active practice screen's deck library."""
    sample = Sample(handle)

    def entries(array, kind, count=None):
        sample.expect(array, kind)
        capacity, = struct.unpack("<i", sample.read(array + 24, 4))
        count = capacity if count is None else count
        if not 0 <= count <= capacity <= 256:
            raise Unavailable
        return (item for (item,) in struct.iter_unpack("<Q", sample.read(array + 32, count * 8))) if count else ()

    try:
        view, home = _owner_view(sample, owner, practice=True)
        cell = sample.expect(sample.member(view, "_deckCellForUser"), "RoomMatchDeckCell")
        button = sample.expect(sample.member(cell, "<DeckButton>k__BackingField"), "UIDeckButton")
        text = sample.expect(sample.member(button, "_nameText"), "Text")
        name = sample.text(sample.member(text, "m_text"))
        model = sample.expect(sample.member(owner, "_model"), "PracticeBattleModel")
        library = sample.expect(sample.member(model, "<DeckListForUser>k__BackingField"), "UserDeckInfo")
        field = "DeckList" if layout.member(handle, library, "DeckList") else "<DeckList>k__BackingField"
        groups = sample.member(library, field)
        matched = None
        for group in entries(groups, "DeckInfoList[]"):
            sample.expect(group, "DeckInfoList")
            collection = sample.member(group, "DeckInfoDataList")
            if layout.class_name(handle, collection) == "List`1":
                array = sample.read_ptr(collection + 16)
                limit, = struct.unpack("<i", sample.read(collection + 24, 4))
            else:
                array, limit = collection, None
            for address in entries(array, "DeckInfo[]", limit):
                sample.expect(address, "DeckInfo")
                if sample.text(sample.member(address, "DeckName")) == name:
                    if matched is not None:
                        return None
                    matched = address
        if matched is not None:
            deck = read_deck_info(handle, matched)
            if deck and deck['name'] == name and sample.stable():
                return dict(deck, mode=PRACTICE_MODE, battle_format=PRACTICE_BATTLE_FORMAT,
                            matching=False, home=home)
    except (Unavailable, UnicodeError, struct.error):
        pass
    return None


def _read_preparation(handle, owner):
    if layout.class_name(handle, owner) == "PracticeBattlePresenter":
        return read_practice_prepared(handle, owner)
    return read_prepared(handle, owner)


def read_next_from_result(handle, view):
    """Read the result page's own selection for the next match."""
    from international_reader import view_lifecycle

    sample = Sample(handle)
    try:
        sample.expect(view, "BattleView")
        if not sample.member(view, "m_CachedPtr") or view_lifecycle(handle, view) != "ended":
            return None
        result = sample.expect(sample.member(view, "_battleResultView"), "BattleResultView")
        page = sample.expect(sample.member(result, "_resultLastPage"), "BattleResultLastPage")
        parts = sample.expect(sample.member(page, "_matchingParts"), "ResultLastPageMatchingParts")
        if (not sample.member(page, "m_CachedPtr") or
                not sample.member(page, "_isFinishAnimation", "<B") or
                not sample.member(parts, "_isDeckChangeButtonEnable", "<B")):
            return None
        selected = sample.expect(sample.member(parts, "_currentDeck"), "ReactiveProperty`1")
        deck = sample.expect(sample.member(selected, "currentValue"), "DeckInfo")
        deck_id = sample.member(deck, "DeckId", "<i")
        format_id = sample.member(deck, "DeckFormatId", "<i")
        craft = sample.member(deck, "ClassId", "<i")
        view_data = sample.expect(sample.member(page, "_lastPageData"), "ResultLastPageViewData")
        domain = sample.expect(sample.member(view_data, "_domainData"), "ResultLastPageData")
        mode = sample.member(domain, "BattleType", "<i")
        matching_now = bool(sample.member(page, "_isDoMatching", "<B"))
        name = sample.text(sample.member(deck, "DeckName"))
        button = sample.expect(sample.member(parts, "_useDeckButton"), "UIDeckButton")
        label = sample.expect(sample.member(button, "_nameText"), "Text")
        if sample.text(sample.member(label, "m_text")) != name:
            return None
        cards = sample.cards(deck)
        if sample.stable() and view_lifecycle(handle, view) == "ended":
            return {"id": deck_id, "format": format_id, "mode": mode, "name": name,
                    "cards": cards, "craft": craft, "matching": matching_now,
                    "battle_format": PRACTICE_BATTLE_FORMAT if mode == PRACTICE_MODE else format_id}
    except (Unavailable, UnicodeError, struct.error):
        return None


def _hits(data, needle):
    off = data.find(needle)
    while off >= 0:
        yield off
        off = data.find(needle, off + 1)


def _owner_class(handle, klass):
    if not klass or klass % 8 or memory.read_ptr(handle, klass + 120) != klass:
        return False
    name_ptr = memory.read_ptr(handle, klass + 16)
    ns_ptr = memory.read_ptr(handle, klass + 24)
    if not name_ptr or not ns_ptr:
        return False
    for name, namespace in ((b"RandomMatchPresenter\0", b"Wizard2.Presentation.RandomMatch\0"),
                            (b"PracticeBattlePresenter\0", b"Wizard2.Presentation.Practice\0")):
        if (memory.read_mem(handle, name_ptr, len(name)) == name and
                memory.read_mem(handle, ns_ptr, len(namespace)) == namespace):
            return True
    return False


def _read_location(pid, created):
    if not created:
        return None
    try:
        data = json.loads(LOCATION_CACHE.read_bytes())
        if data["version"] != 1 or data["pid"] != pid or data["created"] != created:
            return None
        location = tuple(data[key] for key in ("owner", "klass", "home"))
        if all(type(ptr) is int and 0x10000 <= ptr < (1 << 47) and ptr % 8 == 0 for ptr in location):
            return location
    except (OSError, UnicodeError, ValueError, KeyError, TypeError):
        pass
    return None


def _write_cache(path, data):
    temp = None
    try:
        path.parent.mkdir(parents=True, exist_ok=True)
        with tempfile.NamedTemporaryFile("w", encoding="utf-8", dir=path.parent,
                                         prefix=".battle-reader-", delete=False) as out:
            temp = Path(out.name)
            json.dump(data, out)
        temp.replace(path)
    except OSError:
        pass  # Address hints should never prevent reading the game.
    finally:
        if temp is not None:
            try:
                temp.unlink(missing_ok=True)
            except OSError:
                pass


def _write_location(pid, created, location):
    owner, klass, home = location
    _write_cache(LOCATION_CACHE, dict(version=1, pid=pid, created=created, owner=owner,
                                      klass=klass, home=home))


def _battle_view(handle, view):
    from international_reader import view_lifecycle

    if type(view) is not int or not 0x10000 <= view < (1 << 47) or view % 8:
        return None
    sample = Sample(handle)
    try:
        sample.expect(view, 'BattleView')
        native = sample.member(view, 'm_CachedPtr')
        phase = view_lifecycle(handle, view)
        if native and phase in ('active', 'mulligan', 'ended') and sample.stable():
            return view, native, phase
    except (Unavailable, struct.error):
        pass
    return None


def _read_process_cache(path, pid, created):
    if not created:
        return None
    try:
        data = json.loads(path.read_bytes())
        if data['version'] == 1 and data['pid'] == pid and data['created'] == created:
            return data
    except (OSError, ValueError, KeyError, TypeError):
        pass
    return None


def _read_current_home_owner(handle, home, klass):
    sample = Sample(handle)
    try:
        sample.expect(home, "HomeTransitionPresenter")
        owner = sample.member(home, "<CurrentHomeContent>k__BackingField")
        if owner:
            current = sample.read_ptr(owner)
            if (current == klass or _owner_class(handle, current)) and sample.stable():
                return owner
    except (Unavailable, struct.error):
        pass
    return None


def locate_owner(handle, klass=None, stop=None, *, near=None, practice_class=None):
    from international_reader import chunks, _range_distance

    def scan(ranges):
        return chunks(handle, ranges, time.monotonic() + 18, 3 * 1024**3,
                      pulse=stop, pulse_bytes=8 * 1024**2)

    def find_class(ranges):
        names = set()
        types = set()
        for base, data in scan(ranges):
            for name in (b"RandomMatchPresenter\0", b"PracticeBattlePresenter\0"):
                for off in _hits(data, name):
                    names.add(base + off)
                    types.add(name)
        found = set()
        if names:
            needles = [struct.pack("<Q", address) for address in sorted(names)]
            for base, data in scan(private):
                for needle in needles:
                    for off in _hits(data, needle):
                        candidate = base + off - 16
                        if _owner_class(handle, candidate):
                            found.add(candidate)
                            if len(found) == len(types):
                                return found
        return found

    private = processes.regions(handle, private_only=True)
    classes = {address for address in (klass, practice_class) if address and _owner_class(handle, address)}
    if not classes:
        mapped = processes.regions(handle, mapped_name="global-metadata.dat")
        classes = find_class(mapped) if mapped else set()
        if not classes:
            classes = find_class(processes.regions(handle))
    if not classes:
        return None, None
    if near:
        private.sort(key=lambda rng: _range_distance(rng, near))
    needles = {address: struct.pack("<Q", address) for address in classes}
    for base, data in scan(private):
        for address, needle in needles.items():
            for off in _hits(data, needle):
                owner = base + off
                if owner % 8:
                    continue
                try:
                    sample = Sample(handle)
                    if layout.class_name(handle, owner) == "PracticeBattlePresenter":
                        _owner_view(sample, owner, practice=True)
                    else:
                        _owner_view(sample, owner)
                    if sample.stable():
                        return owner, address
                except Unavailable:
                    pass
    return None, klass if klass in classes else min(classes)


class Monitor:
    """Save verified game selections and confirm the deck used in each match."""

    def __init__(self, pid, *, wait_for_class=False):
        self._owner_class_hint = None
        self._practice_class_hint = None
        self._presenter_hint = None
        self._presenter_changed = threading.Event()
        self._class_ready = threading.Event()
        if not wait_for_class:
            self._class_ready.set()
        self.sample = (0, None)
        self.selection = (0, None)
        self._practice_screen = (None, None)
        self.view = None
        self._process = None
        self._view_identity = None
        self._view_phase = None
        self._confirmed = None
        self._saved_selection = (None, None)
        self._save_retry = (None, 0)
        self._unverified_start = None
        self._stopping = threading.Event()
        self._thread = threading.Thread(target=self._run, args=(pid,), daemon=True)
        self._thread.start()

    def set_owner_class(self, klass):
        self._owner_class_hint = klass
        self._class_ready.set()

    def set_practice_class(self, klass):
        self._practice_class_hint = klass
        self._class_ready.set()
        self._presenter_changed.set()

    def note_presenter(self, owner):
        self._presenter_hint = owner, time.monotonic()
        self._presenter_changed.set()

    def note_match(self, handle, owner):
        """Capture the deck as the game commits to the match, before the scene changes."""
        self.note_presenter(owner)
        self.clear_practice_selection()
        selected = read_prepared(handle, owner, starting=True) if handle else None
        if selected:
            self._remember_selection(dict(selected, opening_signal=True))
        else:
            self._reject_start("matching")

    def note_practice_selection(self, handle, view, address):
        if not address:
            self.clear_practice_selection(view)
            return
        sample = Sample(handle)
        try:
            sample.expect(view, "PracticeBattle")
            deck = read_deck_info(handle, address)
            if deck and sample.member(view, "m_CachedPtr") and sample.stable():
                self._practice_screen = view, deck
                self._remember_selection(dict(deck, mode=PRACTICE_MODE,
                                              battle_format=PRACTICE_BATTLE_FORMAT, matching=False))
        except (Unavailable, struct.error):
            pass

    def clear_practice_selection(self, view=None):
        current, deck = getattr(self, "_practice_screen", (None, None))
        if view is None or current == view:
            if view is not None and deck is not None:
                self._recent_practice = time.monotonic(), deck
            self._practice_screen = (None, None)

    def note_practice_start(self, handle, address, deck_id, format_id):
        deck = read_deck_info(handle, address)
        if deck is not None and (deck["id"], deck["format"]) != (deck_id, format_id):
            deck = None
        if deck is None:
            now = time.monotonic()
            at, hidden = getattr(self, "_recent_practice", (0, None))
            selected_at, selected = self.selection
            candidates = (getattr(self, "_practice_screen", (None, None))[1],
                          hidden if 0 <= now - at <= 20 else None,
                          selected if selected and selected.get('mode') == PRACTICE_MODE
                          and 0 <= now - selected_at <= 20 else None)
            deck = next((item for item in candidates if item and (item['id'], item['format']) == (deck_id, format_id)), None)
            if deck is None:
                self._reject_start("practice")
                return False
        pinned = dict(deck, mode=PRACTICE_MODE, battle_format=PRACTICE_BATTLE_FORMAT,
                      matching=False, opening_signal=True)
        self._remember_selection(pinned)
        self._recent_practice = (0, None)
        return True

    def _save_active(self, deck, *, opening=False, signature=None):
        from constructed_decks import save

        signature = signature or _selection_signature(deck)
        if signature is None:
            return None
        name, _, craft, format_id = signature
        saved_signature, stored = getattr(self, "_saved_selection", (None, None))
        if signature == saved_signature and not opening:
            return stored
        failed_signature, retry_at = getattr(self, "_save_retry", (None, 0))
        now = time.monotonic()
        if failed_signature == signature and now < retry_at:
            return None
        try:
            stored = save(name, deck["cards"], craft=craft, format_id=format_id, use=True)
        except (OSError, ValueError) as exc:
            self._save_retry = (signature, now + _SAVE_RETRY_SEC)
            print("自动启用游戏卡组失败：", exc, flush=True)
            return None
        self._saved_selection = signature, stored
        self._save_retry = None, 0
        if not opening:
            print("当前卡组：已自动启用「%s」" % name, flush=True)
        return stored

    def _remember_selection(self, deck):
        """Publish a verified own selection; never let polling replace an opening signal."""
        signature = _selection_signature(deck)
        if signature is None:
            return
        with _STATE_LOCK:
            now = time.monotonic()
            at, current = self.sample
            opening = bool(deck.get("opening_signal"))
            pending = getattr(self, "_unverified_start", None)
            if opening or (pending == "matching" and deck.get("matching") and not deck.get("result_view")):
                pending = self._unverified_start = None
            if not opening and current and current.get("opening_signal") and 0 <= now - at <= 90:
                # A user can cancel matchmaking then choose another deck on the
                # same screen. Give the original request time to leave the screen.
                changed_back_on_screen = (now - at >= 1 and not deck.get("matching")
                                          and current.get("mode") == deck.get("mode")
                                          and current.get("result_view") == deck.get("result_view")
                                          and _selection_signature(current) != signature)
                if not changed_back_on_screen:
                    return
            self.selection = (now, deck)
            self.sample = self.selection if not pending and (opening or deck.get("matching")) else (0, None)
            if opening:
                self._save_handoff(deck)
            self._save_active(deck, signature=signature)

    def _reject_start(self, source):
        with _STATE_LOCK:
            self.sample = (0, None)
            self._unverified_start = source
            self._save_handoff(None)

    def current_selection(self, max_age=2):
        _, practice_deck = getattr(self, "_practice_screen", (None, None))
        if practice_deck is not None:
            return {"name": practice_deck["name"], "cards": practice_deck["cards"]}
        at, deck = self.selection
        if deck is None or not 0 <= time.monotonic() - at <= max_age:
            return None
        return {"name": deck["name"], "cards": deck["cards"]}

    def note_opening(self):
        """Pin the last confirmed screen selection through the mulligan."""
        with _STATE_LOCK:
            if getattr(self, "_unverified_start", None):
                return
            now = time.monotonic()
            at, candidate = self.sample
            if candidate and candidate.get("opening_signal"):
                if 0 <= now - at <= 90:
                    return
                self.sample = (0, None)
                candidate = None
            at_selected, selected = self.selection
            if candidate and 0 <= now - at <= 90:
                self.sample = (now, dict(candidate, opening_signal=True))
            elif selected and 0 <= now - at_selected <= 20:
                self.sample = (now, dict(selected, opening_signal=True))
            opening = self.sample[1]
            if opening and opening.get('opening_signal'):
                self._save_handoff(opening)

    def _save_handoff(self, deck):
        if self._process:
            pid, created = self._process
            _write_cache(HANDOFF_CACHE, dict(version=1, pid=pid, created=created, at=time.time(), deck=deck))

    def opening_selection(self):
        at, deck = self.sample
        if deck and 0 <= time.monotonic() - at <= 90 and (deck.get('opening_signal') or deck.get('matching')):
            return {'name': deck['name'], 'cards': deck['cards']}
        return None

    def observe_view(self, handle, observed=None):
        """Use this process's live view and reject destroyed or replaced objects."""
        view = observed if observed is not None else self.view
        identity = _battle_view(handle, view)
        if not identity:
            return None
        with _STATE_LOCK:
            key = identity[:2]
            if observed is None and key != self._view_identity:
                return None
            self.view = view
            previous_phase = getattr(self, "_view_phase", None)
            if key != self._view_identity or (identity[2] == 'mulligan' and previous_phase in ('active', 'ended')):
                self._view_identity = key
                self._confirmed = None
                if identity[2] == 'mulligan':
                    self.note_opening()
                self._persist_battle()
            self._view_phase = identity[2]
        return identity

    def _persist_battle(self):
        if self._process and self._view_identity:
            pid, created = self._process
            view, native = self._view_identity
            _write_cache(BATTLE_CACHE, dict(version=1, pid=pid, created=created,
                                           view=view, native=native, deck=self._confirmed))

    def take_for_opening(self, handle, view, frame, *, identity=None):
        if not view:
            return None
        with _STATE_LOCK:
            identity = identity or self.observe_view(handle, view)
            return self._confirm_opening(handle, view, frame, identity)

    def _confirm_opening(self, handle, view, frame, identity):
        if (not identity or self._view_identity != identity[:2]
                or identity[0] != view or identity[2] not in ('active', 'mulligan')):
            return None
        if self._confirmed is not None:
            return self._confirmed
        if getattr(self, "_unverified_start", None):
            return None
        if self.sample[1] is None and (identity[2] == 'mulligan' or (
                frame.get('turn', 99) <= 1 and not frame.get('played') and not frame.get('destroyed'))):
            self.note_opening()
        candidate = self.sample
        at, deck = candidate
        if not deck:
            return None
        confirmed_opening = bool(deck.get('opening_signal') or deck.get('matching'))
        if not confirmed_opening or not 0 <= time.monotonic() - at <= 90:
            return None
        sample = Sample(handle)
        try:
            sample.expect(view, 'BattleView')
            if (sample.member(view, 'm_CachedPtr') != identity[1] or
                    sample.member(view, '<BattleType>k__BackingField', '<i') != deck['mode'] or
                    sample.member(view, '<BattleFormat>k__BackingField', '<i') != deck.get('battle_format', deck['format']) or
                    (view == deck.get('result_view') and identity[1] == deck.get('result_native', identity[1]))
                    or not sample.stable()):
                return None
        except (Unavailable, struct.error):
            return None
        # The game's selected deck already has all 40 cards. Hand and deck-count
        # updates arrive separately, so neither is required to use that selection.
        stored = self._save_active(deck, opening=True)
        if stored is None:
            return None
        self._confirmed = stored
        self._persist_battle()
        if self.sample is candidate:
            self.sample = (0, None)
        print("对战卡组：已确认「%s」的 %d 张牌" % (deck['name'], len(deck['cards'])), flush=True)
        return stored

    def finish_battle(self):
        with _STATE_LOCK:
            self.sample = (0, None)
            self.selection = (0, None)
            self.clear_practice_selection()
            self._recent_practice = (0, None)
            self._confirmed = None
            self._unverified_start = None
            self._view_phase = 'ended'
            self._persist_battle()
            self._save_handoff(None)

    def stop(self):
        self._stopping.set()
        self._class_ready.set()
        self._presenter_changed.set()
        self._thread.join(timeout=1.5)

    def _run(self, pid):
        from international_reader import process_identity, view_lifecycle

        handle = memory.open_process(pid)
        if not handle:
            return

        def check_stop():
            if self._stopping.is_set() or not memory.process_alive(handle):
                raise InterruptedError

        try:
            try:
                created = process_identity(handle)
            except OSError:
                created = None
            self._process = (pid, created) if created else None
            remembered_battle = _read_process_cache(BATTLE_CACHE, pid, created)
            if remembered_battle and self.view is None:
                identity = _battle_view(handle, remembered_battle.get('view'))
                if identity and identity[1] == remembered_battle.get('native'):
                    self.view, self._view_identity = identity[0], identity[:2]
                    self._view_phase = identity[2]
                    cached = remembered_battle.get('deck')
                    if (identity[2] in ('active', 'mulligan') and isinstance(cached, dict) and
                            _selection_signature(cached) is not None):
                        with _STATE_LOCK:
                            if self._view_identity == identity[:2] and self._confirmed is None:
                                self._confirmed = self._save_active(cached, opening=True) or cached
            handoff = _read_process_cache(HANDOFF_CACHE, pid, created)
            if handoff and isinstance(handoff.get('at'), (int, float)):
                cached = handoff.get('deck')
                age = time.time() - handoff['at']
                if (isinstance(cached, dict) and isinstance(cached.get('cards'), list) and
                        len(cached['cards']) == 40 and 0 <= age <= 20 and self.selection[1] is None):
                    self.selection = (time.monotonic() - age, cached)
                    if self.sample[1] is None and (cached.get('matching') or cached.get('opening_signal')):
                        self.sample = self.selection
            remembered = _read_location(pid, created)
            if remembered and _owner_class(handle, remembered[1]):
                owner, klass, home = remembered
            else:
                self._class_ready.wait(2)
                owner = home = None
                klass = self._owner_class_hint
            next_scan = 0
            near = owner or home
            last_hint = None
            presenter_changed = getattr(self, '_presenter_changed', None)
            next_handoff = 0
            while not self._stopping.is_set() and memory.process_alive(handle):
                confirmed_before_read = self._confirmed
                hint = getattr(self, '_presenter_hint', None)
                if hint != last_hint and hint:
                    hinted_owner, _ = hint
                    hinted_class = memory.read_ptr(handle, hinted_owner)
                    if _owner_class(handle, hinted_class):
                        owner, klass, near = hinted_owner, hinted_class, hinted_owner
                last_hint = hint
                if owner and memory.read_ptr(handle, owner) != klass:
                    owner = None
                result_view = self.view
                cached_slot = layout.member(handle, result_view, 'm_CachedPtr') if result_view else None
                result_native = memory.read_ptr(handle, cached_slot) if cached_slot else None
                phase = (view_lifecycle(handle, result_view)
                         if result_native else None)
                result_deck = read_next_from_result(handle, result_view) if phase == 'ended' else None
                in_match = phase in ('active', 'mulligan')
                prepared = _read_preparation(handle, owner) if owner and not in_match else None
                if prepared is None and home and klass and not in_match:
                    current = _read_current_home_owner(handle, home, klass)
                    if current and current != owner:
                        owner = current
                        klass = memory.read_ptr(handle, owner)
                        prepared = _read_preparation(handle, owner)
                home_slot = layout.member(handle, home, 'm_CachedPtr') if home and not in_match else None
                home_alive = bool(home_slot and memory.read_ptr(handle, home_slot))
                hint_is_settling = hint and time.monotonic() - hint[1] < .65
                if (prepared is None and result_deck is None and phase not in ('active', 'mulligan')
                        and not home_alive and not hint_is_settling
                        and (not next_scan or time.monotonic() - self.selection[0] >= 5)):
                    if time.monotonic() >= next_scan:
                        practice_class = getattr(self, '_practice_class_hint', None)
                        def scan_pulse():
                            check_stop()
                            if (getattr(self, '_presenter_hint', None) != hint or
                                    getattr(self, '_practice_class_hint', None) != practice_class):
                                raise PresenterChanged
                        try:
                            owner, klass = locate_owner(handle, klass or self._owner_class_hint, scan_pulse,
                                                        near=near, practice_class=practice_class)
                        except PresenterChanged:
                            continue
                        next_scan = time.monotonic() + (2 if klass else 8)
                        prepared = _read_preparation(handle, owner) if owner else None
                # Save the verified screen as soon as it is known, even while
                # its deck button is still changing after a format switch.
                verified_home = None
                if owner and not prepared and not home_alive and not in_match:
                    try:
                        sample = Sample(handle)
                        _, new_home = _owner_view(sample, owner, practice=layout.class_name(handle, owner) == "PracticeBattlePresenter")
                        if sample.stable():
                            verified_home = new_home
                    except Unavailable:
                        pass
                if prepared:
                    verified_home = prepared["home"]
                if verified_home:
                    home = verified_home
                    near = owner
                    location = (owner, klass, home)
                    if created and location != remembered:
                        _write_location(pid, created, location)
                        remembered = location
                now = time.monotonic()
                selected = prepared if prepared is not None else result_deck
                if selected is not None:
                    if prepared is None:
                        selected = dict(selected, result_view=result_view, result_native=result_native)
                    with _STATE_LOCK:
                        if self._confirmed is confirmed_before_read:
                            self._remember_selection(selected)
                            if self.selection[1] is selected and not self._unverified_start and now >= next_handoff:
                                self._save_handoff(selected)
                                next_handoff = now + 5
                if presenter_changed is None:
                    self._stopping.wait(0.08)
                elif not self._stopping.is_set():
                    presenter_changed.wait(0.08)
                    presenter_changed.clear()
        except InterruptedError:
            pass
        finally:
            self.sample = (0, None)
            for key in list(layout._FIELDS):
                if key[0] != handle:
                    continue
                layout._FIELDS.pop(key, None)
            memory.kernel32.CloseHandle(handle)
