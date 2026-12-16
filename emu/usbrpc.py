"""The Models' USB MIDI port, for Elektron Transfer and Elektroid.

On the hardware, Transfer and Elektroid manage files over USB MIDI with
Elektron's SysEx file protocol: a ping that names the device, then list,
read, write and delete on the +Drive's projects and sounds. The Model:Cycles
firmware has the whole protocol (MidiRpcDispatcher, Midi::handleSysexRpc),
but digiemu does not model the board's USB device, only the DIN port.

This makes a USB MIDI port out of what is there:

- A second pair of virtual MIDI ports, named as the hardware's USB port is
  named ([usb] port_name in the device file), stands in for the USB cable.
- What a tool sends there goes into the DIN port's receive ring, in chunks
  of CHUNK bytes GAP_S apart (emulated time): fast enough for a project in
  seconds rather than minutes, slow enough that the firmware's SysEx buffer
  keeps up.
- The firmware's RPC entry ([usb] rpc_entry, 0x40080880 on Model:Cycles
  1.13) drops a request unless it came from USB (interface 2 or 4); DIN is
  interface 8 or 0x10. A code hook there relabels DIN as USB.
- A message too big for the DIN path (Transfer's 32 KB sample blocks)
  goes in as a short stand-in, and the RPC entry hook points the firmware
  at the whole message, copied to a scratch page (BIG, SCRATCH).
- The firmware answers through its USB writer, which hands the driver a
  buffer ([usb] usb_send, 0x400828fe: buffer at sp+4, length at sp+8). A
  code hook there takes the bytes and sends them out of the virtual port.

The addresses were found and used on Model:Cycles 1.13 to restore 39
projects and 633 sounds from Transfer backups into a digiemu +Drive, and
found on Model:Samples 1.13 by aligning its code with the Cycles'. They
are per firmware, so only a firmware whose device file lists them gets this.

Not yet known: whether Transfer accepts a port that is not a USB device (it
may look for Elektron's USB ids), and whether Elektroid on Linux lists
virtual ALSA ports (it lists hardware ports). Elektroid on macOS opens ports
through RtMidi, which lists virtual ports too.
"""
import collections
import os
import struct
import threading

from unicorn import UC_HOOK_CODE
from unicorn.m68k_const import UC_M68K_REG_A7

from emu import midi
from emu.pit import PENDING_STEP, interrupt_level

# Elektron's SysEx header for the file protocol: manufacturer 00 20 3C, then
# 10 00 (the "device" and "product" bytes Transfer and Elektroid send).
HEADER = bytes([0xF0, 0x00, 0x20, 0x3C, 0x10, 0x00])
DIN_INTERFACES = (8, 0x10)
USB_INTERFACE = 2
CHUNK = 512                    # bytes per delivery: 1 KB overflowed a buffer
# The DIN receive path holds a SysEx of up to about 32 KB (measured on
# Model:Samples 1.13: 32,793 bytes answered, 32,827 dropped), and Transfer
# writes samples in 32 KB blocks, 37,481 bytes as SysEx. A file-protocol
# message longer than BIG goes through DIN as a stand-in -- its first
# STAND_IN bytes and F7 -- and the RPC entry hook points the firmware at the
# whole message, copied to SCRATCH: the RPC entry takes the raw SysEx, F0 to
# F7, at sp+4 with its length at sp+8, and decodes it where it lies.
BIG = 16 * 1024
STAND_IN = 256
SCRATCH = 0x5F000000           # outside DDR and every device; one 1 MB page
SCRATCH_SIZE = 0x100000
# DIGIEMU_USB_LOG=1: one line per message each way (sequence, opcode, sizes),
# to see where a tool's exchange stops.
LOG = os.environ.get('DIGIEMU_USB_LOG', '') not in ('', '0')
GAP_S = 0.005                  # emulated seconds between deliveries


def _u32(uc, address):
    return struct.unpack('>I', bytes(uc.mem_read(address, 4)))[0]


def config_for(device, sha256):
    """-> {'rpc_entry', 'usb_send', 'port_name'} for the firmware with
    `sha256` on `device`, or None when its device file has no [usb] table
    for that firmware."""
    for cfg in getattr(device, 'usb', None) or ():
        if cfg.get('sha256') == sha256:
            return cfg
    return None


def _map_scratch(m):
    """Map SCRATCH, once: through the machine's own page map when it has
    one (so a snapshot keeps it), else straight on the engine."""
    ensure = getattr(m, 'ensure', None)
    if ensure is not None:
        ensure(SCRATCH)
        return
    try:
        m.uc.mem_map(SCRATCH, SCRATCH_SIZE)
    except Exception:                                 # noqa: BLE001
        pass                                          # already mapped


def seed_release_header(uc, address, syx):
    """Write the .syx's release header (the container's first 32 bytes: the
    build and version the software-version request answers with) where MAIN
    OS caches it, and mark it loaded. -> the version, e.g. '1.13'."""
    from dt2.container import container
    header = bytes(container(syx)[:32])
    if not header.startswith(b'ELE3'):
        raise ValueError('%s: no ELE3 release header' % syx)
    uc.mem_write(address, header)
    uc.mem_write(address - 4, struct.pack('>I', 1))
    return header[12:24].strip(b'\0 ').decode('latin1')


class UsbRpc:
    """The USB MIDI port's emulator side: an event source for
    longrun.spin, like midi.MidiIn.

    put() takes bytes from any thread; `reply(bytes)` is called (on the
    emulator thread) with what the firmware sends to USB.
    """

    def __init__(self, rpc_entry, usb_send, reply):
        self.rpc_entry = rpc_entry
        self.usb_send = usb_send
        self._reply = reply
        self._lock = threading.Lock()
        self._pending = collections.deque()      # whole messages, in order
        self._buf = bytearray()                  # the message being sent
        self.m = None
        self.ips = None
        self._due = 0
        self.received = 0
        self.delivered = 0
        self.replied = 0
        self.relabelled = 0
        self._big = collections.deque()          # (stand-in, whole message)
        self.swapped = 0
        # The last messages each way, always kept (cheap: only a message's
        # head is decoded), so a stall report can say where an exchange
        # stopped without DIGIEMU_USB_LOG.
        self.history = collections.deque(maxlen=HISTORY)

    # -- the hooks ------------------------------------------------------------
    def install(self, m):
        uc = m.uc

        def gate(uc, address, size, data):
            sp = uc.reg_read(UC_M68K_REG_A7)
            if _u32(uc, sp + 12) in DIN_INTERFACES:
                uc.mem_write(sp + 12, struct.pack('>I', USB_INTERFACE))
                self.relabelled += 1
                self._swap(m, sp)

        def usb_send(uc, address, size, data):
            sp = uc.reg_read(UC_M68K_REG_A7)
            buf, n = _u32(uc, sp + 4), _u32(uc, sp + 8)
            if 0 < n <= 0x10000:
                out = bytes(uc.mem_read(buf, n))
                self.replied += len(out)
                self.history.append(('out', brief(out)))
                if LOG:
                    _log('out', out)
                self._reply(out)

        uc.hook_add(UC_HOOK_CODE, gate, begin=self.rpc_entry,
                    end=self.rpc_entry)
        uc.hook_add(UC_HOOK_CODE, usb_send, begin=self.usb_send,
                    end=self.usb_send)
        return self

    def _swap(self, m, sp):
        """At the RPC entry: if the message the firmware got is the stand-in
        for a big one, point its arguments at the whole message instead."""
        uc = m.uc
        with self._lock:
            if not self._big:
                return
            n = _u32(uc, sp + 8)
            if n != STAND_IN + 1:
                return
            got = bytes(uc.mem_read(_u32(uc, sp + 4), n))
            for i, (stand_in, whole) in enumerate(self._big):
                if stand_in == got:
                    break
            else:
                return                   # a stand-in DIN garbled: no swap
            for _ in range(i + 1):       # and any older one DIN dropped
                stand_in, whole = self._big.popleft()
        _map_scratch(m)
        uc.mem_write(SCRATCH, whole)
        uc.mem_write(sp + 4, struct.pack('>II', SCRATCH, len(whole)))
        self.swapped += 1
        self.history.append(('big', '%d bytes handed over' % len(whole)))
        if LOG:
            print('[usb] whole message of %d bytes handed over' % len(whole),
                  flush=True)

    # -- what a tool sends ------------------------------------------------------
    def put(self, data):
        if LOG:
            _log('in ', data)
        data = bytes(data)
        self.history.append(('in ', brief(data)))
        with self._lock:
            if (len(data) > BIG and len(data) <= SCRATCH_SIZE
                    and data.startswith(HEADER) and data.endswith(b'\xf7')):
                stand_in = data[:STAND_IN] + b'\xf7'
                self._big.append((stand_in, data))
                data = stand_in
            self._pending.append(data)
            self.received += len(data)

    def state(self):
        """-> lines on what this port holds now and its last messages,
        for a stall report."""
        with self._lock:
            pending = sum(len(d) for d in self._pending)
            lines = ['in %d bytes, %d delivered, %d still to deliver '
                     '(%d queued messages), %d big messages waiting; '
                     'out %d bytes; %d swapped'
                     % (self.received, self.delivered,
                        len(self._buf) + pending, len(self._pending),
                        len(self._big), self.replied, self.swapped)]
            lines += ['%s %s' % h for h in self.history]
        return lines

    def attach(self, m, ips):
        self.m, self.ips = m, ips

    def set_ips(self, ips):
        self.ips = ips

    def _chunk(self):
        """-> the next CHUNK bytes to deliver (without taking them), b''
        when there are none."""
        with self._lock:
            while len(self._buf) < CHUNK and self._pending:
                self._buf += self._pending.popleft()
            return bytes(self._buf[:CHUNK])

    def step(self, done, remaining=None):
        """longrun.spin: instructions until the next chunk is due, or
        None when there is nothing to send."""
        if self.m is None or not self._chunk():
            return None
        if done < self._due:
            return self._due - done
        return PENDING_STEP

    def service(self, done):
        """longrun.spin: deliver a chunk now. -> True if the PC changed."""
        if self.m is None or done < self._due:
            return False
        data = self._chunk()
        if not data:
            return False
        level = interrupt_level(self.m, midi.RX_VECTOR)
        if level is None or not midi._take(self.m, midi.RX_VECTOR):
            return False                   # masked: `step` tries again
        # The vector is taken (its handler runs next), so the bytes go in
        # now, before the handler reads the ring.
        midi.feed(self.m, data)
        with self._lock:
            del self._buf[:len(data)]
        self.delivered += len(data)
        self._due = done + int((self.ips or 0) * GAP_S)
        return True


class UsbPort:
    """The host side: virtual MIDI ports named as the hardware's USB port,
    joined to a UsbRpc."""

    def __init__(self, name, rpc_entry, usb_send):
        self.name = name
        self.host = midi.HostMidi(name, self._from_host)
        self.rpc = UsbRpc(rpc_entry, usb_send, self.host.send)
        self.problems = list(self.host.problems)

    def _from_host(self, msg):
        # The file protocol, and anything else a tool sends (a DAW on the
        # USB port plays the Cycles over it, as on the hardware).
        self.rpc.put(msg)

    def close(self):
        self.host.close()


# -- the protocol's framing, as Elektroid's src/connectors/elektron.c has it --
def encode(raw):
    """8-bit bytes -> SysEx-safe 7-bit groups: each 7 bytes become a byte of
    their high bits, then the 7 low parts."""
    out = bytearray()
    for i in range(0, len(raw), 7):
        chunk = raw[i:i + 7]
        high = 0
        for k in range(7):
            high <<= 1
            if k < len(chunk) and chunk[k] & 0x80:
                high |= 1
        out.append(high)
        out += bytes(b & 0x7F for b in chunk)
    return bytes(out)


def decode(packed):
    out = bytearray()
    for i in range(0, len(packed), 8):
        high, body = packed[i], packed[i + 1:i + 8]
        for k, b in enumerate(body):
            out.append(b | (0x80 if high & (1 << (6 - k)) else 0))
    return bytes(out)


def request(seq, payload):
    """-> the SysEx for request `payload` (opcode first) with sequence
    number `seq`."""
    body = struct.pack('>HH', seq & 0xFFFF, 0) + bytes(payload)
    return HEADER + encode(body) + b'\xf7'


def response(sysex):
    """-> a reply's decoded body (seq, 0, opcode | 0x80, ...), or None for a
    SysEx that is not the file protocol."""
    sysex = bytes(sysex)
    if not sysex.startswith(HEADER) or not sysex.endswith(b'\xf7'):
        return None
    return decode(sysex[len(HEADER):-1])


def describe(sysex):
    """-> one line about a SysEx message for DIGIEMU_USB_LOG: its size, and
    for the file protocol its sequence number, opcode and decoded size, with
    the first decoded bytes after the opcode."""
    sysex = bytes(sysex)
    body = response(sysex)
    if body is None or len(body) < 5:
        return '%d bytes, not the file protocol: %s' % (
            len(sysex), sysex[:16].hex())
    seq = struct.unpack('>H', body[:2])[0]
    return 'seq %d op 0x%02x, %d bytes (%d decoded): %s' % (
        seq, body[4], len(sysex), len(body), body[5:29].hex())


HISTORY = 16


def brief(sysex):
    """-> describe() of a message's head only: its size, and for the file
    protocol its sequence number and opcode. Cheap for a 37 KB block."""
    sysex = bytes(sysex)
    if not sysex.startswith(HEADER) or not sysex.endswith(b'\xf7'):
        return '%d bytes, not the file protocol: %s' % (
            len(sysex), sysex[:16].hex())
    body = decode(sysex[len(HEADER):-1][:24])
    if len(body) < 5:
        return '%d bytes' % len(sysex)
    seq = struct.unpack('>H', body[:2])[0]
    return 'seq %d op 0x%02x, %d bytes: %s' % (
        seq, body[4], len(sysex), body[5:21].hex())


def _log(what, sysex):
    print('[usb] %s %s' % (what, describe(sysex)), flush=True)


def describe_ping(body):
    """-> 'id 27, "Model Cycles"' from a ping reply's body."""
    # seq(2) 0(2) 0x81, then the device id and its opcode list (count,
    # opcodes) and its name. The Models send a 4-byte id; the Digitone 1.44
    # one byte (14 16 01 02 ...: id 20, 22 opcodes).
    try:
        for width in (4, 1):
            ident = int.from_bytes(body[5:5 + width], 'big')
            n = body[5 + width]
            name = body[6 + width + n:].split(b'\0')[0]
            if ident <= 0xFFFF and name and all(32 <= c < 127 for c in name):
                return 'device id %d, %d opcodes, name %r' % (
                    ident, n, name.decode('latin1'))
        return body.hex()
    except IndexError:
        return body.hex()


PING = (0x01,)


def ping_port(name, timeout=3.0):
    """Ping the device on the MIDI port called `name` (a part of it is
    enough), as Transfer and Elektroid do first. -> its reply body, or None."""
    import time
    rt = midi._rtmidi()
    port_in, port_out = rt.MidiIn(name='digiemu ping'), \
        rt.MidiOut(name='digiemu ping')
    ins = [i for i, n in enumerate(port_in.get_ports()) if name in n]
    outs = [i for i, n in enumerate(port_out.get_ports()) if name in n]
    if not ins or not outs:
        raise OSError('no MIDI port matching %r (inputs: %s)'
                      % (name, ', '.join(port_in.get_ports()) or 'none'))
    got = []
    port_in.ignore_types(sysex=False, timing=True, active_sense=True)
    port_in.set_callback(lambda ev, _d: got.append(bytes(ev[0])))
    port_in.open_port(ins[0])
    port_out.open_port(outs[0])
    port_out.send_message(list(request(0, PING)))
    end = time.monotonic() + timeout
    try:
        while time.monotonic() < end:
            for msg in got:
                body = response(msg)
                if body and len(body) > 4 and body[4] == 0x81:
                    return body
            time.sleep(0.02)
    finally:
        port_in.close_port()
        port_out.close_port()
    return None


def selftest(folder, ms=3000):
    """Ping a firmware folder's session headless, through the two hooks and
    the chunked DIN delivery, without any MIDI ports. -> the reply body or
    None."""
    import json
    from unittest import mock
    from emu import bootstrap, portable, session
    with open(os.path.join(folder, 'firmware.json')) as f:
        syx_name = json.load(f)['release']['syx_name']
    paths = bootstrap.FirmwarePaths(root=folder, syx_name=syx_name,
                                    devices_dir=portable.devices_dir())
    out = bytearray()
    with mock.patch.dict(os.environ, paths.env()):
        from emu import device as devices
        dev, fw = devices.identify(paths.syx)
        cfg = config_for(dev, fw.sha256)
        if cfg is None:
            raise OSError('%s %s has no [[usb]] in its device file'
                          % (dev.name, fw.version))
        rpc = UsbRpc(cfg['rpc_entry'], cfg['usb_send'], out.extend)
        s = session.Session(paths.gui, paths.syx, audio=False,
                            on_machine=lambda x: rpc.install(x.m))
        if cfg.get('release_header') is not None:
            seed_release_header(s.m.uc, cfg['release_header'], paths.syx)
        try:
            rpc.attach(s.m, s.ips)
            s.sources = tuple(s.sources) + (rpc,)
            s.run_ms(100)
            rpc.put(request(0, PING))
            waited = 0
            while waited < ms and s.halted is None:
                s.run_ms(20)
                waited += 20
                for msg in midi.Parser().feed(bytes(out)):
                    body = response(bytes(msg))
                    if body and len(body) > 4 and body[4] == 0x81:
                        return body
            if s.halted:
                raise RuntimeError('firmware halted: %s' % s.halted)
        finally:
            s.close()
    return None


def main(argv):
    import argparse
    p = argparse.ArgumentParser(
        prog='python -m emu.usbrpc',
        description='Check a Model\'s USB MIDI port.')
    g = p.add_mutually_exclusive_group(required=True)
    g.add_argument('--ping', metavar='PORT',
                   help='ping the device on a MIDI port, as Transfer does '
                        '(run digiemu first; PORT: e.g. "Model:Cycles")')
    g.add_argument('--selftest', metavar='FIRMWARE_FOLDER',
                   help='ping a firmware folder\'s session headless, with no '
                        'MIDI ports (e.g. ~/Library/Application Support/'
                        'digiemu/firmware/mc-1.13-44fe5862)')
    args = p.parse_args(argv)
    try:
        if args.ping:
            body = ping_port(args.ping)
        else:
            body = selftest(os.path.expanduser(args.selftest))
    except (OSError, RuntimeError) as exc:
        print('failed: %s' % exc)
        return 1
    if body is None:
        print('no reply')
        return 1
    print('reply: %s' % describe_ping(body))
    return 0


if __name__ == '__main__':
    import sys
    sys.exit(main(sys.argv[1:]))
