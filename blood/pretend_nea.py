"""A pretend Néa for `parity.py sync`. The Python version's own `sync_nea_ble` and the Blood
version's `nea.sync` read the same generated recordings from it, through the same faults, and
everything either one sends, waits for, prints and stores is compared."""

import asyncio
import contextlib
import random
import shutil
import struct
import subprocess
import types

import bleak
from nea_ingest import fixture_generator, sefam_ble

START = 0x60010000
NAME, ADDRESS = "1265R00000001BLE", "nea-1"


def frame(opcode, body):
    f = bytes([0x40, 0, len(body) & 0xFF, 2, opcode]) + body + b"\xfd"
    return f + bytes([sum(f) & 0xFF])


class Nea:
    """The device: a ring of memory that recordings are written into, the oldest overwritten."""

    def __init__(self, size, offset, mtu=203):
        self.size, self.at, self.mtu = size, START + offset, mtu
        self.memory = bytearray(b"\xff" * size)
        self.older = self.count = 0
        self.edit_header = lambda b: None
        self.serial = b"1265R00000001"

    def record(self, minutes, damage=None):
        raw = bytearray(fixture_generator.make_synthetic_ble_sessions(1, minutes)[0][2]) if minutes else bytearray(79)
        raw[:4] = b"\xa1\xfe\x00\x04"
        struct.pack_into("<I", raw, 4, self.older)
        struct.pack_into("<I", raw, 10, 1793052000 + self.count * 86400)
        raw[20] = 0x35
        if damage:
            damage(raw)
        raw[2] = sum(raw[3:]) & 0xFF
        for i, b in enumerate(raw):
            self.memory[(self.at - START + i) % self.size] = b
        self.older, self.at, self.count = self.at, START + (self.at - START + len(raw)) % self.size, self.count + 1


class Visit:
    """One sync's radio, with this visit's faults. The same seed gives both versions the same ones."""

    def __init__(self, nea, seed=0, loss=0.0, late=0.0, damage=0.0, extra=0.0, spoil=None, refuse=(), absent=(), nearby=True, pairing=None, broken=None):
        self.nea, self.dice = nea, random.Random(seed)
        self.loss, self.late, self.damage, self.extra = loss, late, damage, extra
        self.spoil, self.refuse, self.absent, self.nearby, self.pairing, self.broken = dict(spoil or {}), refuse, absent, nearby, pairing, broken
        self.log, self.parts, self.ready, self.held = [], b"", [], []
        self.is_open = False
        self.to_hear = [("Someone's headphones", "other", False), (NAME, ADDRESS, False), (NAME, ADDRESS, True)] if nearby else [("", "other", False)]

    def connect(self, address):
        self.log.append(("connect", address))
        if self.broken:
            raise bleak.exc.BleakError(self.broken)
        if address in self.absent:
            raise bleak.exc.BleakError(f"Device with address {address} was not found")
        self.is_open = True

    def close(self):
        """Closing after a connection that never came about is harmless, and only Blood does it."""
        if self.is_open:
            self.log.append("close")
        self.is_open = False

    def subscribe(self):
        self.log.append("subscribe")
        if self.pairing:
            self.pairing -= 1
            raise bleak.exc.BleakError('Error Domain=CBATTErrorDomain Code=15 "Encryption is insufficient."')

    def write(self, packet):
        self.log.append(packet.hex())
        assert packet[:1] in (b"@", b"#") and len(packet) <= 20
        if packet[0] == 0x40:
            self.answer(packet)
        else:
            self.parts = packet[4:] if packet[3] == 1 else self.parts + packet[4:]
            if packet[2] == packet[3]:
                self.answer(self.parts)

    def answer(self, asked):
        assert asked == sefam_ble.nea_compute_command(b"@" + asked[4:-2]), "a frame the Python version would not send"
        n, op, args = self.nea, asked[4], asked[5:-2]
        if chr(op) in self.refuse:
            return self.send(frame(0xFB, b""))
        if op == ord("U"):
            at, size = struct.unpack(">IH", args)
            assert START <= at and at + size <= START + n.size and 0 < size <= 98, (hex(at), size)
            data = bytearray(n.memory[at - START : at - START + size])
            for where, times in self.spoil.items():
                if times and at <= where < at + size:
                    data[where - at] ^= 1
                    self.spoil[where] -= 1
            step = self.dice.choice((30, 50, 98))
            for i in range(0, size, step):
                self.send(frame(op, (args[4:] if i == 0 else b"") + bytes(data[i : i + step])))
            if self.dice.random() < 0.8:
                self.send(frame(op, b"\0"))
            return None
        newest = bytearray(79)
        newest[:2] = b"\xa1\xfe"
        struct.pack_into("<I", newest, 4, n.older)
        n.edit_header(newest)
        body = {
            "g": b"8\0", "&": n.serial, "i": b"VER :A010600", "+": struct.pack(">I", 3600 * 1234 + 1000) + b"\0",
            "!": bytes([80, 0x5E, 70, 140, 40, 10, 30, 60, 60, 0x8B, 0x79, 1, 1, 4, 3, 1, 9, 0]) + bytes(18),
            "Y": struct.pack(">HIIII", 8, START, n.size, n.at, 0x60000000), "C": bytes(newest),
        }[chr(op)]
        return self.send(frame(op, body))

    def send(self, whole):
        if self.dice.random() < self.damage:
            whole = bytearray(whole)
            whole[self.dice.randrange(1, len(whole))] ^= 0x10
        cut = self.dice.choice((20, 56, 180))
        parts = [bytes(whole)] if len(whole) <= cut else [
            b"##" + bytes([-(-len(whole) // cut), i // cut + 1]) + bytes(whole[i : i + cut]) for i in range(0, len(whole), cut)
        ]
        for p in parts:
            if self.dice.random() < self.loss:
                continue
            (self.held if self.dice.random() < self.late else self.ready).append(p)
            if self.dice.random() < self.extra:
                self.ready.append(p)

    def waited(self, seconds):
        """Nothing came in time. What was late arrives now."""
        self.log.append("waited 0.08" if seconds <= 0.081 else "waited 2.5" if seconds <= 2.6 else "waited 5")
        self.ready, self.held = self.ready + self.held, []


def run_python(visit, db, raw, address, count, full):
    """The Python version's own code; only bleak and the waiting are replaced."""

    class Client:
        def __init__(self, target, timeout):
            self.address, self.mtu_size = getattr(target, "address", target), visit.nea.mtu

        async def __aenter__(self):
            visit.connect(self.address)

        async def __aexit__(self, *_):
            visit.close()

        async def start_notify(self, _uuid, heard):
            visit.subscribe()
            visit.heard = heard

        async def stop_notify(self, _uuid):
            pass

        async def read_gatt_char(self, _uuid):
            visit.log.append("pair")

        async def write_gatt_char(self, uuid, packet, response):
            assert uuid == sefam_ble.NEA_WRITE_UUID and response is False
            visit.write(bytes(packet))
            deliver()

    def deliver():
        ready, visit.ready = visit.ready, []
        for p in ready:
            visit.heard(None, bytearray(p))

    class Scanner:
        def __init__(self, detection_callback):
            self.found = detection_callback

        async def __aenter__(self):
            visit.log.append("scan")
            if visit.broken:
                raise bleak.exc.BleakError(visit.broken)
            for name, address, has_service in visit.to_hear:
                uuids = [sefam_ble.NEA_SERVICE_UUID] if has_service else []
                self.found(types.SimpleNamespace(name=name, address=address), types.SimpleNamespace(local_name=name, service_uuids=uuids, rssi=-50))

        async def __aexit__(self, *_):
            pass

    async def wait_for(what, timeout):
        task = asyncio.ensure_future(what)
        await asyncio.sleep(0)
        await asyncio.sleep(0)
        if task.done():
            return task.result()
        task.cancel()
        with contextlib.suppress(asyncio.CancelledError):
            await task
        if timeout < 9:
            visit.waited(timeout)
            deliver()
        raise asyncio.TimeoutError

    async def no_sleep(_seconds):
        pass

    said, before = [], (sefam_ble.asyncio, bleak.BleakClient, bleak.BleakScanner)
    sefam_ble.asyncio = types.SimpleNamespace(
        wait_for=wait_for, sleep=no_sleep, Queue=asyncio.Queue, Event=asyncio.Event, TimeoutError=asyncio.TimeoutError, QueueEmpty=asyncio.QueueEmpty)
    bleak.BleakClient, bleak.BleakScanner = Client, Scanner
    try:
        r = asyncio.run(sefam_ble.sync_nea_ble(address=address or None, db_path=db, raw_dir=raw, max_sessions=count, full_resync=full, progress_cb=said.append))
        return said, (r.sessions_read, r.sessions_added, r.sessions_updated, r.sessions_skipped, r.warnings[:10])
    except sefam_ble.BleSyncError as e:
        return said, str(e)
    finally:
        sefam_ble.asyncio, bleak.BleakClient, bleak.BleakScanner = before


def run_blood(program, visit, db, raw, address, count, full):
    p = subprocess.Popen([program, db, raw, address, str(count), "full" if full else ""], stdin=subprocess.PIPE, stdout=subprocess.PIPE, stderr=subprocess.PIPE, text=True)
    said, warnings, counts = [], [], None
    hear = iter(visit.to_hear)
    for line in p.stdout:
        line = line.rstrip("\n")
        if not line.startswith("> "):
            if line.startswith("  [WARN] "):
                warnings.append(line[9:])
            elif ": read " in line:
                counts = tuple(int(x.split()[0].lstrip("+~=")) for x in line.split(": read ")[1].split(", "))
            elif "Sleep dates:" not in line and "Raw archive saved:" not in line:
                said.append(line.removeprefix("[BLE] "))
            continue
        what, *rest = line[2:].split(" ")
        out = "ok"
        try:
            if what == "scan":
                visit.log.append("scan")
                if visit.broken:
                    raise bleak.exc.BleakError(visit.broken)
            elif what == "heard":
                h = next(hear, None)
                out = f"{h[0]}\t{h[1]}\t{int(h[2])}" if h else "-"
            elif what == "connect":
                visit.connect(rest[0])
                out = str(visit.nea.mtu)
            elif what == "subscribe":
                visit.subscribe()
            elif what == "write":
                visit.write(bytes.fromhex(rest[0]))
            elif what == "next":
                if visit.ready:
                    out = visit.ready.pop(0).hex()
                else:
                    out = "-"
                    if int(rest[0]):
                        visit.waited(int(rest[0]) / 1000)
            elif what == "close":
                visit.close()
            else:
                visit.log.append(what)
        except bleak.exc.BleakError as e:
            out = f"! {e}"
        p.stdin.write(out + "\n")
        p.stdin.flush()
    err = p.stderr.read().strip()
    return said, (err.replace("`nea sync`", "`nea-ingest`") if p.wait() else (*counts, warnings))


def stories():
    """Each story is a device and the visits made to it: `(name, nea, [(before, visit, options)])`."""
    def grow(*minutes):
        return lambda n: [n.record(m) for m in minutes]

    plain = Nea(0x4000, 0)
    yield "a new device, then nothing new, then two more, then all again", plain, [
        (grow(60, 61, 0, 7, 1), {}, {}), (grow(), {}, {}), (grow(30, 90), {}, {}), (grow(), {}, {"full": True}), (grow(5), {}, {"count": 0}), (grow(5), {}, {"count": 1})]
    for offset in (0x1000 - 79, 0x1000 - 78, 0x1000 - 40, 0x1000 - 1, 0x1000 - 200, 0x1000 - 499, 0x1000 - 499 - 79):
        yield f"a ring that wraps at {offset:#x}", Nea(0x1000, offset), [(grow(60, 60, 60), {}, {}), (grow(60, 60, 60, 60, 60), {}, {}), (grow(), {}, {"full": True})]
    yield "a small packet size", Nea(0x4000, 0, mtu=23), [(grow(60, 10), {}, {})]
    n = Nea(0x4000, 0)
    yield "pairing", n, [(grow(60), {"pairing": 1}, {}), (grow(3), {"pairing": 9}, {}), (grow(), {"pairing": 9}, {"address": "typed"})]
    yield "an address that no longer answers", Nea(0x4000, 0), [
        (grow(60), {}, {"address": "typed"}), (grow(3), {"absent": ("typed",)}, {}), (grow(3), {"absent": (ADDRESS,), "nearby": False}, {}), (grow(), {"absent": ("other",)}, {"address": "other"})]
    yield "nobody near", Nea(0x4000, 0), [(grow(1), {"nearby": False}, {})]
    for why in ("Bluetooth access is denied by the user for the current application. Check macOS privacy settings.", "Bluetooth powered off", "Something else"):
        yield why, Nea(0x4000, 0), [(grow(1), {"broken": why}, {}), (grow(1), {"broken": why}, {"address": "typed"})]
    for op in "g&i+!YCU":
        yield f"@{op} refused", Nea(0x4000, 0), [(grow(20), {"refuse": op}, {})]
    for times in (1, 2, 99):
        yield f"a byte damaged {times} times", Nea(0x4000, 0), [(grow(60, 60, 60), {"spoil": {START + 499 + 200: times}}, {}), (grow(3), {}, {})]
        yield f"a header damaged {times} times", Nea(0x4000, 0), [(grow(60, 60, 60), {"spoil": {START + 499 + 30: times}}, {}), (grow(3), {"spoil": {START + 499: times}}, {"full": True})]
    for edit in (lambda b: b.__setitem__(0, 0), lambda b: struct.pack_into("<I", b, 4, 0), lambda b: struct.pack_into("<I", b, 4, START + 5), lambda b: struct.pack_into("<I", b, 4, START + 1041 - 30)):
        n = Nea(0x4000, 0)
        n.edit_header = edit
        yield "a newest header that points nowhere good", n, [(grow(60, 60, 0), {}, {})]
    n = Nea(0x4000, 0)
    n.record(20)
    n.record(20, lambda b: struct.pack_into("<I", b, 4, n.older + (79 + 140) * 2))
    yield "a recording that points forward", n, [(grow(20), {}, {})]
    n = Nea(0x4000, 0)
    n.serial = b" ab\0"
    yield "a short serial", n, [(grow(20), {}, {})]
    yield "a very long recording", Nea(0x30000, 0x100), [(grow(19000), {}, {}), (grow(5), {}, {})]
    for seed in range(60):
        dice = random.Random(seed)
        size = dice.choice((0x800, 0x1000, 0x2000))
        visits = []
        for k in range(3):
            faults = {"seed": seed * 10 + k, **{f: dice.choice((0, 0, 0.005, 0.02)) for f in ("loss", "late", "damage", "extra")}}
            options = {"full": dice.random() < 0.2, "count": dice.choice((100, 100, 2)), "address": dice.choice(("", "", "typed"))}
            visits.append((grow(*[dice.randrange(0, 120) for _ in range(dice.randrange(1, 9))]), faults, options))
        yield f"random faults {seed}", Nea(size, dice.randrange(size)), visits


def check(program, tmp, problems, compare):
    visits = answered = failed = 0
    totals = {"sent": 0, "waited": 0}
    for number, (name, nea, plan) in enumerate(stories()):
        folder = tmp / str(number)
        folder.mkdir()
        for k, (before, faults, options) in enumerate(plan):
            before(nea)
            where = f"{name}, visit {k + 1}"
            args = (options.get("address", ""), options.get("count", 100), options.get("full", False))
            a, b = Visit(nea, **faults), Visit(nea, **faults)
            said_a, end_a = run_python(a, folder / "py.sqlite", folder / "py", *args)
            said_b, end_b = run_blood(program, b, folder / "bl.sqlite", folder / "bl", *args)
            for what, x, y in (("radio", a.log, b.log), ("progress", said_a, said_b), ("result", end_a, end_b)):
                if x != y:
                    at = next((i for i, (p, q) in enumerate(zip(x, y)) if p != q), min(len(x), len(y))) if isinstance(x, list) else 0
                    problems.append(f"{where}: {what} differs at {at}: {x[at:at + 3] if isinstance(x, list) else x!r} in Python, {y[at:at + 3] if isinstance(y, list) else y!r} in Blood")
            visits += 1
            failed += isinstance(end_a, str)
            answered += 0 if isinstance(end_a, str) else end_a[0]
            totals["sent"] += sum(isinstance(x, str) and x[:2] in ("40", "23") for x in a.log)
            totals["waited"] += sum(isinstance(x, str) and x.startswith("waited") for x in a.log)
        # The connections are closed, so the files are complete.
        compare(folder / "py.sqlite", folder / "bl.sqlite", name)
        shutil.rmtree(folder)
    print(f"Bluetooth sync: {number + 1} devices, {visits} visits ({failed} meant to fail), {answered} recordings read, {totals['sent']} packets sent, {totals['waited']} waits")
