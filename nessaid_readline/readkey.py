# Copyright 2021 by Saithalavi M, saithalavi@gmail.com
# All rights reserved.
# This file is part of the Nessaid readline Framework, nessaid_readline python package
# and is released under the "MIT License Agreement". Please see the LICENSE
# file included as part of this package.
#

import sys
import time

import nessaid_readline.key as key


class PlatformNotSupported(Exception):
    pass


class ReadKeyError(Exception):
    pass


if sys.platform.startswith("linux") or sys.platform == "darwin":

    import os
    import tty # noqa
    import select # noqa
    import termios # pylint: disable=import-error
    import fcntl # pylint: disable=import-error

    _ESC = 0x1B
    _CSI = 0x5B  # '['
    _SS3 = 0x4F  # 'O'
    _DEL = 0x7F
    _BACKSPACE_CTRL_H = 0x08

    _ESCAPE_WAIT = 0.1   # seconds to wait for the next byte of an escape/CSI sequence
    _RUNE_WAIT = 0.05    # seconds to wait for the next byte of a UTF-8 sequence

    def _is_csi_terminator(b):
        return 0x41 <= b <= 0x5A or b == 0x7E  # 'A'-'Z' or '~'

    def _setup_tty(stdin):
        old_settings = None
        try:
            fd = stdin.fileno()
            old_settings = termios.tcgetattr(fd)
            tty.setraw(stdin.fileno())
        finally:
            return old_settings

    def _restore_tty(stdin, old_settings):
        try:
            fd = stdin.fileno()
            termios.tcsetattr(fd, termios.TCSADRAIN, old_settings)
        except Exception:
            pass

    class _RawByteReader:
        """
        Reads single raw bytes off a non-blocking fd, with select()-based
        waits. This lets escape and UTF-8 sequences be assembled one byte
        at a time -- the same way the reference Go implementation does --
        instead of decoding whatever the text layer happened to have
        buffered up already, which is what let bytes belonging to the next
        keypress get silently discarded.
        """

        def __init__(self, fd):
            self._fd = fd

        def read_byte(self, timeout):
            """timeout=None blocks until a byte is available. Otherwise waits
            up to `timeout` seconds and returns None if nothing arrives."""
            pending = timeout
            start = time.monotonic()
            while True:
                r, _, x = select.select([self._fd], [], [self._fd], pending)
                if x:
                    raise ReadKeyError("Exception in stdin FD")
                if r:
                    b = os.read(self._fd, 1)
                    if not b:
                        raise ReadKeyError("EOF on stdin")
                    return b[0]
                if pending is None:
                    continue
                elapsed = time.monotonic() - start
                if elapsed >= pending:
                    return None
                pending = timeout - elapsed

        def byte_available(self):
            r, _, _ = select.select([self._fd], [], [], 0)
            return bool(r)

    def _read_unicode_char(reader, first_byte):
        """Assembles one Unicode code point starting with `first_byte`,
        waiting a short time for continuation bytes as needed. Mirrors the
        Go reader's utf8.FullRune based loop instead of relying on Python's
        text-mode stdin to have already decoded a possibly incomplete
        multi-byte sequence."""
        buf = bytes([first_byte])
        while len(buf) < 4:
            try:
                return buf.decode("utf-8")
            except UnicodeDecodeError as e:
                if e.reason != "unexpected end of data":
                    break  # genuinely malformed, don't wait for more bytes
                b = reader.read_byte(_RUNE_WAIT)
                if b is None:
                    break
                buf += bytes([b])
        return buf.decode("utf-8", errors="replace")

    def _read_escape_key(reader, sequence):
        """The initial ESC byte has already been consumed by the caller.
        Appends exactly one resolved key to `sequence`, possibly preceded
        by standalone ESC entries if the user pressed ESC repeatedly in a
        row before the actual escape/CSI sequence (or the next ordinary
        key) arrived."""
        while True:
            b2 = reader.read_byte(_ESCAPE_WAIT)
            if b2 is None:
                sequence.append(key.ESC)
                return
            if b2 == _ESC:
                sequence.append(key.ESC)
                continue
            break

        if b2 not in (_CSI, _SS3):
            # Alt+key combo -- not produced by the Go reader, but kept here
            # since nessaid_readline.key defines ALT_* / CTRL_ALT_* keys.
            if b2 >= 0x80:
                sequence.append("\x1b" + _read_unicode_char(reader, b2))
            else:
                sequence.append("\x1b" + chr(b2))
            return

        seq = bytearray((_ESC, b2))
        while True:
            b = reader.read_byte(_ESCAPE_WAIT)
            if b is None:
                break
            seq.append(b)
            if _is_csi_terminator(b):
                break
        sequence.append(seq.decode("latin-1"))

    def _read_sequence(stdin, single_char=False):
        fd = stdin.fileno()
        old_settings = _setup_tty(stdin)
        fl = fcntl.fcntl(fd, fcntl.F_GETFL)
        try:
            fcntl.fcntl(fd, fcntl.F_SETFL, fl | os.O_NONBLOCK) # pylint: disable=maybe-no-member
            reader = _RawByteReader(fd)
            sequence = []

            while True:
                b = reader.read_byte(None)

                if b == _ESC:
                    _read_escape_key(reader, sequence)
                elif b == key.CR.encode()[0]:
                    sequence.append(key.CR)
                elif b == key.LF.encode()[0]:
                    sequence.append(key.LF)
                elif b in (_DEL, _BACKSPACE_CTRL_H):
                    sequence.append(key.BACKSPACE)
                elif b == key.TAB.encode()[0]:
                    sequence.append(key.TAB)
                elif b < 0x80:
                    sequence.append(chr(b))
                else:
                    sequence.append(_read_unicode_char(reader, b))

                if single_char or not reader.byte_available():
                    return sequence

        finally:
            fcntl.fcntl(fd, fcntl.F_SETFL, fl)
            _restore_tty(stdin, old_settings)

    def readkey(stdin=None):
        if not stdin:
            stdin = sys.stdin
        try:
            return _read_sequence(stdin, single_char=True)[0]
        except Exception as e:
            raise e

    def readkeys(stdin=None):
        if not stdin:
            stdin = sys.stdin
        try:
            return _read_sequence(stdin)
        except Exception as e:
            raise e

elif sys.platform in ("win32", "cygwin"):

    import msvcrt # noqa

    xlate_dict = {
        8: key.BACKSPACE,
        27: key.ESC,
        7680: key.ALT_A,
        21216: key.INSERT,
        21472: key.DELETE,
        18912: key.PAGE_UP,
        20960: key.PAGE_DOWN,
        18400: key.HOME,
        20448: key.END,
        18656: key.UP,
        20704: key.DOWN,
        19424: key.LEFT,
        19936: key.RIGHT,
    }


    def readkey(stdin=None): # noqa
        try:
            # getwch() reads a wide (UTF-16) character straight from the
            # console input API, matching the Go driver's use of
            # ReadConsoleInputW. getch() reads a single raw console-codepage
            # byte instead, which corrupts any non-ASCII character and can't
            # even be decoded as UTF-8 (it raises UnicodeDecodeError for
            # most accented/international letters).
            ch = msvcrt.getwch()
            a = ord(ch)
            if a == 0 or a == 224:
                b = ord(msvcrt.getwch())
                x = a + (b * 256)
                try:
                    return xlate_dict[x]
                except KeyError:
                    pass
                return x
            else:
                if a in xlate_dict:
                    return xlate_dict[a]
                return ch
        except Exception as e:
            raise e


    def readkeys(stdin=None):
        sequence = []
        while not msvcrt.kbhit():
            time.sleep(.001)
        while msvcrt.kbhit():
            sequence.append(readkey(stdin=stdin))
        return sequence

else:
    raise PlatformNotSupported(sys.platform)
