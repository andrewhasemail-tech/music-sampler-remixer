"""Short ways to write a whole part, for the assistant: drum steps, note steps and chords."""

from app.engine import part_edits
from app.engine.synth import Note

DRUM_PITCHES = {"kick": 36, "snare": 38, "clap": 38, "hat": 42, "hihat": 42, "tom": 45, "crash": 49, "ride": 51}
# Where chords are struck in a bar of 4 beats: (beat, beats held)
COMPING = {
    "hold": ((0, 4),),
    "halves": ((0, 2), (2, 2)),
    "quarters": tuple((b, 0.9) for b in range(4)),
    "offbeats": tuple((b + 0.5, 0.4) for b in range(4)),
    "disco": ((0.5, 0.25), (1, 0.25), (1.5, 0.25), (2.5, 0.25), (3, 0.25), (3.5, 0.25)),
    "funk": ((0, 0.25), (0.75, 0.25), (1.5, 0.5), (2.75, 0.25), (3.5, 0.25)),
    "ballad": ((0, 1.5), (1.5, 0.5), (2, 2)),
    "arpeggio": None,
}


def drum_steps(patterns, beats):
    """{"kick": "x...x..."}: x a hit, X a loud one, o a soft one, anything else a rest. Each
    letter is a sixteenth note, and the pattern repeats to fill the part."""
    notes = []
    for drum, pattern in patterns.items():
        if drum not in DRUM_PITCHES:
            raise ValueError(f"Unknown drum {drum}. Use: {', '.join(DRUM_PITCHES)}.")
        pattern = "".join(str(pattern).split()).replace("|", "")
        if not pattern:
            continue
        for step in range(int(beats * 4)):
            mark = pattern[step % len(pattern)]
            if mark in "xXo":
                notes.append(Note(step / 4, 0.25, DRUM_PITCHES[drum], {"x": 0.8, "X": 1.0, "o": 0.45}[mark]))
    return notes


def note_steps(text, beats, step=0.25):
    """"A2 - . C3 E3+G3": a note name starts a note, - holds it one step longer, . is a rest and
    + plays notes together. Bar lines (|) are ignored. Repeats to fill the part."""
    tokens = text.replace("|", " ").split()
    if not tokens:
        raise ValueError("There are no notes.")
    written, sounding = [], []
    for index, token in enumerate(tokens):
        if token == "-":
            for i in sounding:
                written[i][1] += step
        elif token == ".":
            sounding = []
        else:
            sounding = []
            for name in token.split("+"):
                loud = name.endswith("!")
                sounding.append(len(written))
                written.append([index * step, step, part_edits.note_number(name.rstrip("!")), 1.0 if loud else 0.8])
    length, notes = len(tokens) * step, []
    for turn in range(int(beats / length) + 1):
        for start, held, pitch, velocity in written:
            at = start + turn * length
            if at < beats - 1e-6:
                notes.append(Note(round(at, 4), round(min(held, beats - at), 4), pitch, velocity))
    return notes


def chord_part(chords, beats, rhythm="hold", beats_per_chord=4.0, middle=60):
    """Chords in close positions that move as little as possible from one to the next."""
    if rhythm not in COMPING:
        raise ValueError(f"rhythm must be one of: {', '.join(COMPING)}.")
    if beats_per_chord <= 0 or not chords:
        raise ValueError("Give at least one chord, and more than 0 beats for each.")
    shapes, last = [], None
    for name in chords:
        root, _tones = part_edits.parse_chord(name)
        kind = name.strip()[2 if len(name.strip()) > 1 and name.strip()[1] in "#b" else 1:]
        close = [root + s for s in part_edits.CHORD_STEPS[kind]]
        options = []
        for turn in range(len(close)):
            shape = sorted(close[turn:] + [p + 12 for p in close[:turn]])
            options += [[p + 12 * octave for p in shape] for octave in range(3, 7)]
        def cost(shape):
            centre = abs(sum(shape) / len(shape) - middle)
            moved = 0 if last is None else sum(min(abs(p - q) for q in last) for p in shape)
            return centre * (1 if last is None else 0.4) + moved
        last = min(options, key=cost)
        shapes.append(last)
    notes, turn = [], 0
    while turn * beats_per_chord < beats - 1e-6:
        begin, shape = turn * beats_per_chord, shapes[turn % len(shapes)]
        end = min(begin + beats_per_chord, beats)
        if rhythm == "arpeggio":
            order = shape + shape[-2:0:-1]
            strikes = [(begin + i * 0.5, 0.5, [order[i % len(order)]]) for i in range(int((end - begin) * 2))]
        else:
            strikes = [(bar * 4 + b, held, shape) for bar in range(int(beats // 4) + 1) for b, held in COMPING[rhythm]]
            strikes = [s for s in strikes if begin - 1e-6 <= s[0] < end - 1e-6]
            if not strikes or (rhythm in ("hold", "halves", "ballad") and strikes[0][0] > begin):
                strikes = [(begin, end - begin, shape), *strikes]
        for at, held, pitches in strikes:
            notes += [Note(round(at, 4), round(min(held, end - at), 4), p, 0.75) for p in pitches]
        turn += 1
    return notes


