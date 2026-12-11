"""Read-only replay data for the HTTP spectator page."""
import json

import engine


def _text(value):
    return value if isinstance(value, str) else ""


def _fields(row, *keys):
    return {key: _text(row.get(key)) for key in keys}


def _strings(values):
    return [value for value in values or [] if isinstance(value, str)]


def _public_round(rd, heard):
    # Build the live response from public fields, including inside lists/maps.
    # Never pass through a stored object, the generator seed or the raw log.
    cast = []
    for row in rd["cast"]:
        person = _fields(row, "name", "role", "action", "item_text")
        person["item"] = _strings(row["item"]) if row.get("item") is not None else None
        cast.append(person)

    inventory = rd["inventory"]
    text = rd["text"]
    return {
        **_fields(rd, "theme", "alphabet", "sender", "clue", "liar_rule"),
        "cast": cast,
        "hints": [_fields(hint, "a", "b", "rel") for hint in rd.get("hints", [])],
        "inventory": {
            "axes": [{"label": _text(axis.get("label")), "values": _strings(axis["values"])}
                     for axis in inventory["axes"]],
            "relations": _strings(inventory["relations"]),
            "directed": _strings(inventory.get("directed")),
        },
        "tricks": _strings(rd.get("tricks")),
        "utterances": {
            name: [line if i in heard[name] else None for i, line in enumerate(lines)]
            for name, lines in rd["utterances"].items()
        },
        "text": {
            **_fields(text, "title", "clue_name", "place", "hint_text", "silent"),
            "clock": _fields(text["clock"], "label", "plenty", "half", "low", "zero"),
        },
    }


def _steps(actions, rd, st, ans, heard, limit):
    """Reconstruct only gameplay actions, in the same order as the writes."""
    ticks = 0
    over_limit = 0
    pending = None
    last_approach = None
    seen = {name: set() for name in heard}
    cast = {p["name"] for p in rd["cast"]}
    legacy_counts = dict.fromkeys(heard, 0)
    for t, action, reply in actions:
        kind, sep, raw = action.partition(" ")
        if not sep or kind not in ("note", "listen", "give"):
            continue
        try:
            args = json.loads(raw)
        except json.JSONDecodeError:
            continue
        if not isinstance(args, dict):
            continue
        if kind == "note":
            # Match the MCP limits. Only these two player-supplied strings are public.
            word = str(args["word"]).strip()[:40] if args.get("word") is not None else ""
            guess = str(args["guess"]).strip()[:80] if args.get("guess") is not None else ""
            if word and (guess or args.get("clear") is True):
                yield {"t": t, "kind": kind, "word": word,
                       "guess": None if args.get("clear") is True else guess}
            continue
        name = _text(args.get("name")).strip()
        if name not in cast:
            continue

        step = {"t": t, "kind": kind, "name": name}
        if kind == "give":
            confirm = pending == name and st["over"] and st.get("gave_to") == name
            yield {**step, "confirm": confirm, "changed_mind": last_approach not in (None, name)}
            if confirm:
                return
            last_approach = pending = name
            continue

        pending = None  # Only listen clears the pending give.
        if ticks >= limit:
            # Games with time_warned get one free warning; the next over-limit
            # listen is the real timeout. Older saves timed out on the first.
            over_limit += 1
            fatal = 2 if st.get("time_warned") else 1
            if over_limit >= fatal and st["over"] and st.get("ending") == "timeout":
                yield {"t": t, "kind": "timeout"}
                return
            continue
        ticks += 1
        lines = rd["utterances"].get(name, [])
        if not lines:
            yield {**step, "line": None, "text": None}
            continue
        requested = args.get("line")
        # Explicit lines were validated by MCP before they were logged.
        try:
            if requested not in (None, ""):
                i = int(requested) - 1
            elif (reply or "").startswith((f"{name}：「", f"{name}（又说了一遍）：「")):
                # Before line selection existed, repeated listens cycled through
                # every line. Only inspect the legacy prefix, never publish reply.
                i = legacy_counts[name] % len(lines)
                legacy_counts[name] += 1
            else:
                i = next((j for j in range(len(lines)) if j not in seen[name]), 0)
        except (TypeError, ValueError, OverflowError):
            continue
        # The committed player's heard state is an independent disclosure gate.
        if not 0 <= i < len(lines) or (not st["over"] and i not in heard[name]):
            yield {**step, "line": None, "text": None}
            continue
        seen[name].add(i)
        step.update(line=i + 1, text=lines[i])
        if st["over"]:
            gloss = (ans.get("gloss") or {}).get(name, [])
            if i < len(gloss):
                step["gloss"] = gloss[i]["zh"]
        yield step


def exists(c, rid):
    return c.execute("""SELECT 1 FROM game_replays JOIN games ON games.id = game_replays.game_id
                        WHERE game_replays.replay_id=?""", (rid,)).fetchone() is not None


def data(c, rid):
    # Resolve the public ID and read the game from the same SQLite snapshot.
    c.execute("BEGIN")
    row = c.execute("""SELECT games.id, games.round, games.state
                       FROM game_replays JOIN games ON games.id = game_replays.game_id
                       WHERE game_replays.replay_id=?""", (rid,)).fetchone()
    if row is None:
        return None
    gid, public_round, state = row
    return snapshot(c, rid, gid, json.loads(public_round), json.loads(state))


def snapshot(c, rid, gid, rd, st, *, show_unheard_word_counts=False):
    """Project a game from a snapshot opened by either authorized read route."""
    over = bool(st["over"])
    ans = (json.loads(c.execute("SELECT answer FROM games WHERE id=?", (gid,)).fetchone()[0])
           if over else None)
    heard = {name: engine.heard_set(st, name, len(lines)) for name, lines in rd["utterances"].items()}
    limit = engine.time_limit(rd)
    actions = c.execute("SELECT t, action, reply FROM log WHERE game=? ORDER BY rowid", (gid,))
    visible_round = rd if over else _public_round(rd, heard)
    # The private player may count words without receiving unheard text.
    count_source = rd["utterances"] if show_unheard_word_counts else visible_round["utterances"]
    result = {
        "replay_id": rid, "theme": rd["theme"], "title": rd["text"]["title"], "over": over,
        "round": visible_round,
        "time_limit": limit,
        "utterance_meta": {
            name: [None if line is None else {"n_words": len(line.split())} for line in lines]
            for name, lines in count_source.items()
        },
        "steps": list(_steps(actions, rd, st, ans, heard, limit)),
    }
    if over:
        ending, gave_to = st.get("ending"), st.get("gave_to")
        text = rd["text"]
        result.update(answer=ans, ending=ending, gave_to=gave_to,
                      ending_text=text["endings"].get(ending, "").format(
                          name=gave_to, sender=rd["sender"], recipient=ans.get("target"),
                          relation=ans.get("relation")),
                      clue_translation=text["reveal"].format(
                          clue_name=text["clue_name"], relation=ans.get("relation"),
                          item=ans.get("target_item")))
    return result
