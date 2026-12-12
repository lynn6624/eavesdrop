"""Model search over the rule card and a single player observation.

Word forms are injective within a namespace. Only the optional poly card
allows a relationship and an attribute to share a form. A person's
item is one tuple; a pair's relationship is absent or one oriented fact.
Negative statements constrain those same facts.
"""
from collections import defaultdict
from dataclasses import dataclass
from functools import lru_cache
from itertools import permutations, product
from math import prod


@dataclass(frozen=True)
class Observation:
    sender: str
    people: tuple
    items: tuple
    axes: tuple
    relations: tuple
    directed: tuple
    hints: tuple
    clue: tuple
    lengths: tuple
    heard: tuple
    budget: int
    tricks: tuple
    required_liar: bool
    relationship_coverage: bool
    features: tuple = ()
    relay: tuple = ()


def observe(round_data, selected, *, relationship_coverage=False):
    """Project the fixture to look + selected listen replies. Slots are zero-based."""
    people = tuple(p["name"] for p in round_data["cast"])
    lines = round_data["utterances"]
    inventory = round_data["inventory"]
    lengths = tuple((p, i, len(line.split()))
                    for p in people for i, line in enumerate(lines.get(p, ())))
    available = {(p, i) for p, i, _ in lengths}
    selected = set(selected)
    if selected - available:
        raise ValueError("unknown listen slot")
    tricks = round_data.get("tricks")
    legacy = round_data.get("liar_rule") if not tricks else None
    # Only grammatical rules and the public relay list enter the observation.
    # Sampling choices such as fork probability and visibility are private.
    features = round_data.get("plus", ())
    rules = ("contiguous",) + tuple(k for k in ("hop", "negative", "poly") if k in features) if features else ()
    return Observation(
        round_data["sender"], people,
        tuple((p["name"], tuple(p["item"])) for p in round_data["cast"] if p["item"] is not None),
        tuple(tuple(axis["values"]) for axis in inventory["axes"]),
        tuple(inventory["relations"]), tuple(inventory.get("directed", ())),
        tuple((h["a"], h["b"], h["rel"]) for h in round_data.get("hints", ())),
        tuple(round_data["clue"].split()), lengths,
        tuple((p, i, tuple(lines[p][i].split())) for p, i, _ in lengths if (p, i) in selected),
        round_data.get("time_limit") or len(lengths) + 2,
        tuple(tricks or (("liar",) if legacy else ())), legacy == "one", relationship_coverage,
        rules, tuple(round_data.get("relay", ())),
    )


def interpretations(view):
    """Insert SELF into the clue tail; try every relative position and axis order."""
    n = len(view.axes)
    names = {*view.people, view.sender}
    hop = "hop" in view.features
    if len(view.clue) != n + 3 + hop or names.intersection(view.clue):
        return
    known = {(p, i): words for p, i, words in view.heard}
    for self_word, clue_rel in (view.clue[:2], view.clue[:2][::-1]):
        path = (clue_rel, view.clue[2]) if hop else (clue_rel,)
        if self_word in path:
            continue
        tail = view.clue[2 + hop:]
        def category(w):
            return ('attribute', w) if 'poly' in view.features else w
        for have_pos, have_word in enumerate(tail):
            if view.features and (have_pos not in (0, n) or have_word.startswith("≠")):
                continue
            attribute_words = tail[:have_pos] + tail[have_pos + 1:]
            for axis_order in permutations(range(n)):
                clue_item = tuple(attribute_words[i] for i in axis_order)
                neg = next((i for i, w in enumerate(clue_item) if w.startswith('≠')), None)
                clue_item = tuple(w.removeprefix('≠') for w in clue_item)
                if self_word in clue_item or have_word in clue_item or have_word in path:
                    continue
                for self_pos in range(n + 2):
                    if view.features and self_pos not in (0, n+1, 1 if have_pos == 0 else n):
                        continue
                    for left, right, relation in permutations(range(3)):
                        categories = dict(zip(
                            (self_word, clue_rel, have_word, *map(category, clue_item)),
                            ("self", "relation", "have", *range(n)),
                        ))
                        if len(categories) != n + 3:
                            continue
                        if categories.setdefault(path[-1], "relation") != "relation":
                            continue
                        owns, statements = {}, {}
                        for slot, words in known.items():
                            speaker, _ = slot
                            if len(words) == n + 2 and words[self_pos] == self_word:
                                rest = words[:self_pos] + words[self_pos + 1:]
                                if rest[have_pos] != have_word:
                                    break
                                attrs = rest[:have_pos] + rest[have_pos + 1:]
                                item = tuple(attrs[i] for i in axis_order)
                                if any(w in names or w in (self_word, have_word) or categories.setdefault(category(w), i) != i
                                       for i, w in enumerate(item)):
                                    break
                                owns[slot] = item
                            elif len(words) == 3 and speaker not in words:
                                a, b, w = words[left], words[right], words[relation]
                                a = speaker if a == self_word else a
                                b = speaker if b == self_word else b
                                if (a not in names or b not in names or a == b or w in names
                                        or categories.setdefault(w, "relation") != "relation"):
                                    break
                                statements[slot] = (a, b, w)
                            else:
                                break
                        else:
                            yield clue_item, path, owns, statements, neg


def hypotheses(view):
    if not view.required_liar:
        yield None, None
    if "liar" in view.tricks:
        for speaker in dict.fromkeys(p for p, _, _ in view.lengths):
            yield speaker, None
    if "muddle" in view.tricks:
        for speaker in view.people:
            slots = [(p, i) for p, i, n in view.lengths if p == speaker and n == len(view.axes) + 2]
            if len(slots) == 2:
                for slot in slots:
                    yield None, slot


def item_candidates(view, clue_item, owns, liar, mistaken, candidates):
    true_items, false_items = {}, defaultdict(set)
    for slot, item in owns.items():
        p, _ = slot
        if p == liar or slot == mistaken:
            false_items[p].add(item)
        elif true_items.setdefault(p, item) != item:
            return set()
    visible = dict(view.items)
    vocabulary = [set(words) for words in zip(clue_item, *owns.values())]
    if any(len(words) > len(values) for words, values in zip(vocabulary, view.axes)):
        return set()
    domain_size = prod(map(len, view.axes))
    found = set()
    for person in candidates:
        equal = dict(true_items)
        if equal.setdefault(person, clue_item) != clue_item:
            continue
        if any(item in false_items[p] for p, item in equal.items()):
            continue
        if any(len(items) >= domain_size for p, items in false_items.items()
               if p not in equal and p not in visible):
            continue
        fixed = [(words, visible[p]) for p, words in equal.items() if p in visible]
        negatives = [(words, visible[p]) for p, items in false_items.items()
                     if p in visible and p not in equal for words in sorted(items)]
        # Each axis contributes the set of negative tuples it proves false.
        # Combining axes requires at least one differing coordinate per tuple.
        masks = {0}
        for i, values in enumerate(view.axes):
            required = {}
            for words, item in fixed:
                if required.setdefault(words[i], item[i]) != item[i]:
                    break
            else:
                if len(set(required.values())) == len(required):
                    free = sorted({words[i] for words, _ in negatives} - required.keys())
                    unused = [v for v in values if v not in required.values()]
                    differences = set()
                    for assignment in permutations(unused, len(free)):
                        mapping = required | dict(zip(free, assignment))
                        differences.add(sum(1 << j for j, (words, item) in enumerate(negatives)
                                            if mapping[words[i]] != item[i]))
                    masks = {a | b for a in masks for b in differences}
                    continue
            break
        else:
            if (1 << len(negatives)) - 1 in masks:
                found.add(person)
    return found


def relation_candidates(view, clue_rel, statements, liar, exhaustive, candidates):
    """Each relation word gets a domain; matching enforces a one-to-one lexicon."""
    directed = set(view.directed)
    active = set(view.relations) if view.hints else set(view.relations) - directed
    domains = {fact[2]: active.copy() for fact in statements.values()}
    for word in clue_rel:
        domains.setdefault(word, set(view.relations))
    positives, negatives = defaultdict(list), defaultdict(list)
    for slot, fact in statements.items():
        (negatives if slot[0] == liar else positives)[frozenset(fact[:2])].append(fact)
    hints = {frozenset((a, b)): (a, b, r) for a, b, r in view.hints}
    heard = {(p, i) for p, i, _ in view.heard}
    spare = sum(n == 3 and p != liar and (p, i) not in heard for p, i, n in view.lengths)
    missing = sum(pair not in positives for pair in hints)
    if missing > spare:
        return set()

    def constrain(dom, pair, facts, hint):
        if facts:
            a, b, word = facts[0]
            for x, y, other in facts[1:]:
                if word != other:
                    return False
                if (x, y) != (a, b):
                    dom[word] -= directed
            if hint:
                x, y, meaning = hint
                dom[word] &= {meaning} if meaning not in directed or (x, y) == (a, b) else set()
            for x, y, other in negatives.get(pair, ()):
                if other == word:
                    if (a, b) == (x, y):
                        return False
                    dom[word] &= directed
        if hint:
            a, b, meaning = hint
            for x, y, other in negatives.get(pair, ()):
                if meaning not in directed or (a, b) == (x, y):
                    dom[other].discard(meaning)
        return True

    for pair in positives.keys() | hints.keys():
        if not constrain(domains, pair, positives.get(pair, ()), hints.get(pair)):
            return set()

    def injective(choices, used):
        if not choices:
            return True
        first, *rest = choices
        return any(injective(rest, used | {meaning}) for meaning in first - used)

    found = set()
    for person in candidates:
        middles = [()] if len(clue_rel) == 1 else [(m,) for m in (view.relay or view.people) if m != person]
        for middle in middles:
            nodes = (view.sender, *middle, person)
            dom = {w: values.copy() for w, values in domains.items()}
            required = missing
            for b, a, word in zip(nodes, nodes[1:], clue_rel):
                pair = frozenset((a, b))
                if exhaustive and pair not in positives:
                    required += pair not in hints
                    if required > spare:
                        break
                    dom[word] &= active
                facts = [(a, b, word), *positives.get(pair, ())]
                if not constrain(dom, pair, facts, hints.get(pair)) or not dom[word]:
                    break
            else:
                if injective(sorted(dom.values(), key=len), set()):
                    found.add(person)
                    break
    return found


def alternatives(view, item, owns, neg):
    """A negated value may be replaced by a seen synonym-free form or a new one."""
    if neg is None:
        yield item
        return
    used = {item[neg]} | {words[neg] for words in owns.values()}
    if len(used) > len(view.axes[neg]):
        return
    if len(used) < len(view.axes[neg]):
        used.add('<unused>')
    for w in sorted(used - {item[neg]}):
        yield item[:neg] + (w,) + item[neg+1:]


@lru_cache(maxsize=512)
def candidates(view, exhaustive=None):
    """Return all possible recipients. Exhaustive mode adds a coverage assumption.

    In that mode a matching relationship needs a true utterance, heard or
    still available. The card explicitly requires this coverage for hints.
    """
    if exhaustive is None:
        exhaustive = view.relationship_coverage
    people = set(view.people)
    found = set()
    possible_kinds = tuple(hypotheses(view))
    relations = {}
    items = {}
    for clue_item, path, owns, statements, neg in interpretations(view):
        facts = tuple(statements.items())
        for liar, mistaken in possible_kinds:
            key = (path, facts, liar)
            if key not in relations:
                relations[key] = relation_candidates(view, path, statements, liar, exhaustive, people)
            eligible = relations[key] - found
            if not eligible:
                continue
            key = (clue_item, tuple(owns.items()), neg, liar, mistaken)
            if key not in items:
                items[key] = set()
                for item in alternatives(view, clue_item, owns, neg):
                    items[key].update(item_candidates(view, item, owns, liar, mistaken, people))
            found.update(eligible & items[key])
            if found == people:
                return frozenset(found)
    return frozenset(found)
