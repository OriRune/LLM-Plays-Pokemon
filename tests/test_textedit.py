"""The editor's text and caret (harness/live/textedit.py): one test group per key, no pygame."""
from __future__ import annotations

from harness.live.textedit import TextBuffer


def buf(text: str, caret: int | None = None, **kw) -> TextBuffer:
    return TextBuffer(text, caret, **kw)


def at(b: TextBuffer) -> tuple[str, int]:
    return b.text, b.caret


def test_the_caret_starts_at_the_end_and_replacing_the_text_moves_it_there():
    b = buf("abc")
    assert b.caret == 3
    b.text = "Pokémon"
    assert b.caret == 7
    assert buf("abc", 99).caret == 3 and buf("abc", -5).caret == 0


def test_left_and_right_move_by_characters_and_stop_at_the_ends():
    b = buf("aé\nb", 0)
    b.left()
    assert b.caret == 0
    for want in (1, 2, 3, 4, 4):
        b.right()
        assert b.caret == want
    for want in (3, 2, 1, 0, 0):
        b.left()
        assert b.caret == want
    e = buf("")
    e.left(), e.right()
    assert at(e) == ("", 0)


def test_typing_and_backspace_work_at_the_caret_not_the_end():
    b = buf("Pokmon", 3)
    assert b.insert("é") == 1
    assert at(b) == ("Pokémon", 4)
    b.backspace()
    assert at(b) == ("Pokmon", 3)
    b.text_start()
    b.backspace()  # nothing before the first character
    assert at(b) == ("Pokmon", 0)
    b.insert("xy")
    assert at(b) == ("xyPokmon", 2)


def test_delete_removes_the_character_after_the_caret():
    b = buf("aéb", 1)
    b.delete()
    assert at(b) == ("ab", 1)
    b.text_end()
    b.delete()  # nothing after the last character
    assert at(b) == ("ab", 2)
    e = buf("")
    e.delete(), e.backspace()
    assert at(e) == ("", 0)


def test_delete_and_backspace_join_lines():
    b = buf("ab\ncd", 2)
    b.delete()
    assert at(b) == ("abcd", 2)
    b = buf("ab\ncd", 3)
    b.backspace()
    assert at(b) == ("abcd", 2)


def test_home_and_end_are_the_start_and_end_of_the_line():
    b = buf("one\ntwo é\n\nfour", 6)
    b.home()
    assert b.caret == 4
    b.end()
    assert b.caret == 9
    b.set_caret(10)  # the empty line
    b.home(), b.end()
    assert b.caret == 10
    b.set_caret(0)
    b.home()
    assert b.caret == 0
    b.set_caret(len(b.text))
    b.end()
    assert b.caret == len(b.text)
    one = buf("hello", 2)
    one.home()
    assert one.caret == 0
    one.end()
    assert one.caret == 5


def test_ctrl_home_and_ctrl_end_are_the_ends_of_the_text():
    b = buf("one\ntwo", 5)
    b.text_start()
    assert b.caret == 0
    b.text_end()
    assert b.caret == 7
    e = buf("")
    e.text_start(), e.text_end()
    assert e.caret == 0


def test_up_and_down_keep_the_column_where_the_line_is_long_enough():
    b = buf("abcdef\nab\nabcdefgh", 5)
    b.down()
    assert b.position() == (1, 2)  # the short line: the caret goes to its end
    b.down()
    assert b.position() == (2, 5)  # the column it had comes back
    b.down()
    assert b.position() == (2, 5)  # last line: nothing below
    b.up()
    b.up()
    assert b.position() == (0, 5)
    b.up()
    assert b.position() == (0, 5)  # first line: nothing above
    b.home()
    b.down()
    assert b.position() == (1, 0)


def test_the_remembered_column_is_forgotten_by_any_other_key():
    b = buf("abcdef\nab\nabcdef", 5)
    b.down()
    b.left()  # now column 1
    b.down()
    assert b.position() == (2, 1)


def test_up_and_down_do_nothing_in_one_line_text_and_empty_text():
    b = buf("hello", 2)
    b.up(), b.down()
    assert at(b) == ("hello", 2)
    e = buf("")
    e.up(), e.down()
    assert at(e) == ("", 0)


def test_up_and_down_pass_through_empty_lines():
    b = buf("ab\n\ncd", 2)
    b.down()
    assert b.position() == (1, 0)
    b.down()
    assert b.position() == (2, 2)  # column 2 was wanted


def test_ctrl_left_and_right_move_by_words():
    b = buf("walk to  the Pokémon-Center\nnext", 0)
    seen = []
    for _ in range(6):
        b.word_right()
        seen.append(b.caret)
    assert seen == [4, 7, 12, 20, 27, 32]  # ends of walk, to, the, Pokémon, Center, next
    b.word_right()
    assert b.caret == 32
    back = []
    for _ in range(6):
        b.word_left()
        back.append(b.caret)
    assert back == [28, 21, 13, 9, 5, 0]
    b.word_left()
    assert b.caret == 0


def test_word_moves_skip_runs_of_spaces_and_line_breaks_and_work_on_empty_text():
    b = buf("a   \n  b", 5)
    b.word_left()
    assert b.caret == 0
    b.word_right()
    assert b.caret == 1
    e = buf("")
    e.word_left(), e.word_right()
    assert e.caret == 0
    spaces = buf("   ", 1)
    spaces.word_right()
    assert spaces.caret == 3
    spaces.word_left()
    assert spaces.caret == 0


def test_ctrl_backspace_and_ctrl_delete_remove_one_word():
    b = buf("walk to the door", 11)  # after "the"
    b.backspace_word()
    assert at(b) == ("walk to  door", 8)
    b.delete_word()
    assert at(b) == ("walk to ", 8)
    b.delete_word()  # nothing after
    assert at(b) == ("walk to ", 8)
    b.backspace_word()
    assert at(b) == ("walk ", 5)
    b.backspace_word()
    assert at(b) == ("", 0)
    b.backspace_word(), b.delete_word()
    assert at(b) == ("", 0)
    m = buf("Pokémon go", 7)
    m.backspace_word()
    assert at(m) == (" go", 0)


def test_the_character_limit_cuts_what_is_typed_or_pasted():
    b = buf("abc", 1, max_chars=5)
    assert b.insert("xyz") == 2
    assert at(b) == ("axybc", 3)
    assert b.insert("q") == 0
    b.backspace()
    assert b.insert("é") == 1 and b.text == "axébc"


def test_paste_keeps_line_breaks_in_a_multiline_editor_and_makes_spaces_in_a_one_line_one():
    b = buf("ab", 1)
    b.paste("x\r\ny\nz\tw\x07", multiline=True)
    assert at(b) == ("ax\ny\nz wb", 8)
    o = buf("ab", 1)
    o.paste("x\r\ny\nz\tw\x07", multiline=False)
    assert at(o) == ("ax y z wb", 8)
    p = buf("", max_chars=3)
    assert p.paste("é\nabc", True) == 3 and p.text == "é\na"
    assert buf("a").paste("", True) == 0
