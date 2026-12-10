"""Command-line parsing."""

import pytest

from terminal.commands import ParseError, parse_command


def test_ticker_then_mnemonic():
    command = parse_command("NVDA GP")
    assert command.mnemonic == "GP"
    assert command.ticker == "NVDA"
    assert command.fast == 50
    assert command.slow == 200


def test_lowercase_and_extra_space():
    command = parse_command("  nvda   gp  ")
    assert command.mnemonic == "GP"
    assert command.ticker == "NVDA"


def test_function_first_order():
    command = parse_command("GP NVDA")
    assert command.mnemonic == "GP"
    assert command.ticker == "NVDA"


def test_description_news_and_alias():
    assert parse_command("BRK.B DES").mnemonic == "DES"
    assert parse_command("BRK.B DES").ticker == "BRK.B"
    assert parse_command("NVDA N").ticker == "NVDA"
    assert parse_command("N NVDA").mnemonic == "N"
    assert parse_command("N NVDA").ticker == "NVDA"
    assert parse_command("^GSPC HP").mnemonic == "HP"
    assert parse_command("^GSPC HP").ticker == "^GSPC"
    assert parse_command("BTC/USDT GP").ticker == "BTC/USDT"
    assert parse_command("EURUSD=X GP").ticker == "EURUSD=X"


def test_bare_commands():
    assert parse_command("N").mnemonic == "N"
    assert parse_command("N").ticker is None
    assert parse_command("WEI").mnemonic == "WEI"
    assert parse_command("HELP").mnemonic == "HELP"
    assert parse_command("?").mnemonic == "HELP"
    assert parse_command("quit").mnemonic == "QUIT"


def test_backtest_windows():
    command = parse_command("NVDA BT")
    assert command.mnemonic == "BT"
    assert command.fast == 50 and command.slow == 200
    custom = parse_command("nvda bt 20 100")
    assert custom.fast == 20 and custom.slow == 100


@pytest.mark.parametrize(
    "line",
    [
        "",
        "   ",
        "NVDA",
        "NOPE",
        "NVDA XYZ",
        "NVDA GP extra",
        "NVDA BT 20",
        "NVDA BT fast slow",
        "NVDA BT 100 20",
        "NVDA BT 1 10",
        "WEI NVDA",
        "HELP NVDA",
    ],
)
def test_rejects_bad_lines(line: str):
    with pytest.raises(ParseError):
        parse_command(line)
