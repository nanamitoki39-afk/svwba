"""Shared library for manual imports and verified in-game decks."""

from collections import Counter
from contextlib import contextmanager
import hashlib
import json
import msvcrt
import os
from pathlib import Path
import threading
import time
import uuid

import deckcode


PATH = Path(__file__).resolve().parent / 'gamedata' / 'user_decks.json'
_LOCK = threading.Lock()


def key(deck):
    return deck.get('stats_id') or ('name:' + deck['name'])


def load(path=None, *, legacy_path=None):
    path = Path(path or PATH)
    try:
        with path.open(encoding='utf-8') as handle:
            data = json.load(handle)
    except FileNotFoundError:
        legacy = Path(legacy_path) if legacy_path else path.with_name('user_deck.json')
        try:
            with legacy.open(encoding='utf-8') as handle:
                old = json.load(handle)
        except FileNotFoundError:
            return {'decks': [], 'active': '', 'active_id': ''}
        if not isinstance(old, dict):
            raise ValueError('旧卡组文件格式无效')
        data = {'decks': [{'name': old.get('name') or '原有卡组', 'cards': old.get('cards', [])}]}
    if not isinstance(data, dict) or not isinstance(data.get('decks', []), list):
        raise ValueError('卡组文件格式无效')
    decks = []
    for deck in data.get('decks', []):
        if (not isinstance(deck, dict) or not isinstance(deck.get('name'), str) or
                not deck['name'].strip() or not isinstance(deck.get('cards'), list) or not deck['cards']):
            continue
        try:
            cards = [int(card) for card in deck['cards'] if card]
        except (TypeError, ValueError, OverflowError):
            continue
        if cards and all(0 < card < 1 << 30 for card in cards):
            item = {**deck, 'cards': cards}
            if not isinstance(item.get('stats_id'), str):
                item.pop('stats_id', None)
            decks.append(item)
    # Old files could be edited by hand. Preserve the first deck's historical
    # statistics key and identify any duplicate records independently.
    reserved = {key(deck) for deck in decks}
    seen = set()
    for deck in decks:
        original = key(deck)
        if original in seen:
            salt = 0
            while True:
                token = uuid.uuid5(uuid.NAMESPACE_OID, repr((original, deck['name'], sorted(deck['cards']), salt))).hex
                if token not in reserved:
                    deck['stats_id'] = token
                    reserved.add(token)
                    break
                salt += 1
        seen.add(original)
    if data.get('active_id') is None:
        old = next((item for item in decks if item['name'] == data.get('active')), None)
        _activate(data, old)
    elif data['active_id'] and not any(key(deck) == data['active_id'] for deck in decks):
        _activate(data, None)
    data['decks'] = sorted(decks, key=lambda item: not item.get('pinned'))
    return data


@contextmanager
def _edit(path, *, wait=True):
    path = Path(path or PATH)
    path.parent.mkdir(parents=True, exist_ok=True)
    with _LOCK, path.with_suffix('.json.lock').open('a+b') as lock:
        lock.seek(0)
        msvcrt.locking(lock.fileno(), msvcrt.LK_LOCK if wait else msvcrt.LK_NBLCK, 1)
        try:
            data = load(path)
            previous = json.dumps(data, ensure_ascii=False)
            yield data
            if json.dumps(data, ensure_ascii=False) != previous:
                data['at'] = time.strftime('%Y-%m-%d %H:%M:%S')
                tmp = path.with_suffix('.json.tmp')
                with tmp.open('w', encoding='utf-8') as handle:
                    json.dump(data, handle, ensure_ascii=False, indent=1)
                for delay in (0, 0.01, 0.03):
                    if delay:
                        time.sleep(delay)
                    try:
                        os.replace(tmp, path)
                        break
                    except PermissionError:
                        if delay == 0.03:
                            raise
        finally:
            lock.seek(0)
            msvcrt.locking(lock.fileno(), msvcrt.LK_UNLCK, 1)


def _activate(data, deck):
    data['active_id'] = key(deck) if deck else ''
    data['active'] = deck['name'] if deck else ''


def _first_unpinned(decks):
    return next((index for index, deck in enumerate(decks) if not deck.get('pinned')), len(decks))


def current_key(data, *, fallback=False):
    if fallback and data.get('active_source') == 'game':
        return data.get('fallback_id') or ''
    return data.get('active_id') or ''


def save(name, cards, *, craft=None, format_id=None, use=False, detected=False, path=None):
    from_game = use or detected
    name = name.strip()
    cards = [int(card) for card in cards]
    if not name or not cards or any(not 0 < card < 1 << 30 for card in cards):
        raise ValueError('卡组名或牌表无效')
    wanted = Counter(cards)
    with _edit(path, wait=not from_game) as data:
        deck = next((item for item in data['decks'] if item['name'] == name
                     and Counter(map(int, item['cards'])) == wanted), None)
        if deck is None:
            deck = {'name': name, 'cards': cards, 'stats_id': uuid.uuid4().hex}
            if from_game:
                deck['auto_only'] = True
            data['decks'].insert(_first_unpinned(data['decks']), deck)
        if not from_game:
            deck.pop('auto_only', None)
        if craft in deckcode.CLASSES:
            deck['craft'] = craft
        if format_id in deckcode.MODES:
            deck['format'] = format_id
        if use:
            if data.get('active_source') != 'game':
                data['fallback_id'] = current_key(data)
            _activate(data, deck)
            data['active_source'] = 'game'
    return deck


def change(deck_id, action, name=None, *, path=None):
    with _edit(path) as data:
        deck = next((item for item in data['decks'] if key(item) == deck_id), None)
        if deck is None:  # Older callers may still pass a name.
            deck = next((item for item in data['decks'] if item['name'] == deck_id), None)
        if deck is None:
            return
        current = data['active_id'] == key(deck)
        if action == 'select':
            _activate(data, deck)
            data['active_source'] = 'manual'
        elif action == 'rename':
            if not name or not name.strip():
                return
            deck.setdefault('stats_id', key(deck))
            deck['name'] = name.strip()
            if current:
                _activate(data, deck)
        elif action == 'delete':
            _remove(data, {key(deck)})
        elif action in ('pin', 'unpin'):
            data['decks'].remove(deck)
            if action == 'pin':
                deck['pinned'] = True
                data['decks'].insert(0, deck)
            else:
                deck.pop('pinned', None)
                data['decks'].insert(_first_unpinned(data['decks']), deck)


def _remove(data, ids):
    removed = [deck for deck in data['decks'] if key(deck) in ids]
    remaining = [deck for deck in data['decks'] if key(deck) not in ids]
    data['decks'] = remaining
    if data.get('fallback_id') in ids:
        data['fallback_id'] = ''
    if data['active_id'] in ids:
        replacement = next((deck for deck in remaining if key(deck) == data.get('fallback_id')), None)
        if replacement is None:
            replacement = next((deck for deck in remaining if not deck.get('auto_only')), None)
        _activate(data, replacement)
        data['active_source'] = 'manual'
    return len(removed)


def delete_many(deck_ids, *, path=None):
    with _edit(path) as data:
        return _remove(data, set(deck_ids))


def move(deck_id, target_id, *, after=False, path=None):
    if deck_id == target_id:
        return False
    with _edit(path) as data:
        decks = data['decks']
        by_id = {key(deck): deck for deck in decks}
        deck, target = by_id.get(deck_id), by_id.get(target_id)
        if deck is None or target is None:
            return False
        decks.remove(deck)
        if target.get('pinned'):
            deck['pinned'] = True
        else:
            deck.pop('pinned', None)
        decks.insert(decks.index(target) + int(after), deck)
        return True


def same_name_details(decks, meta):
    groups = {}
    for deck in decks:
        groups.setdefault(deck['name'], []).append(deck)
    labels = {}
    for versions in groups.values():
        if len(versions) < 2:
            continue
        counts = [Counter(deck['cards']) for deck in versions]
        ranges = {}
        for cards in counts:
            for card, qty in cards.items():
                ranges.setdefault(card, set()).add(qty)
        present = Counter(card for cards in counts for card in cards)
        different = [card for card in ranges if len(ranges[card]) > 1 or present[card] < len(versions)]
        names = {card: (meta.get(str(card)) or {}).get('name') or f'#{card}' for card in different}
        name_counts = Counter(names.values())
        tokens = [hashlib.sha256(key(deck).encode('utf-8')).hexdigest().upper() for deck in versions]
        width = 6
        while len({token[:width] for token in tokens}) < len(tokens) and width < 64:
            width += 1
        for deck, cards, token in zip(versions, counts, tokens):
            differences = []
            for card in sorted(different, key=lambda item: (not cards[item], names[item], item))[:3]:
                name = names[card]
                if name_counts[name] > 1:
                    name += f' #{card}'
                differences.append(f'{name}×{cards[card]}')
            labels[key(deck)] = (f'识别码 {token[:width]}', '、'.join(differences))
    return labels


def craft_for(deck, meta):
    if deck.get('craft') in deckcode.CLASSES:
        return deck['craft']
    counts = Counter((meta.get(str(card)) or {}).get('class') for card in deck['cards'])
    eligible = {craft: count for craft, count in counts.items() if craft in deckcode.CLASSES}
    if eligible:
        return max(eligible, key=eligible.get)
    return next((craft for craft, label in deckcode.CLASSES.items() if label in deck['name']), None)


def filter_decks(decks, meta, text='', craft=None, format_id=None):
    query = text.strip().casefold()
    return [deck for deck in decks if query in deck['name'].casefold()
            and (craft is None or craft_for(deck, meta) == craft)
            and (format_id is None or (deck.get('format') or 0) == format_id)]


def export(deck, meta):
    mode = deck.get('format') or 1
    craft = craft_for(deck, meta) or 3
    name = ' '.join(deck['name'].splitlines()).strip('#')
    line = deckcode.encode(Counter(map(int, deck['cards'])).items(), f'{mode}.{craft}')
    return '\n'.join((f'#{name}#', f'#{deckcode.MODES[mode]}#', f'#{deckcode.CLASSES[craft]}#', line,
                      '#在游戏中点击【卡牌】-【新牌组】-【使用牌组码】进行粘贴 #'))
