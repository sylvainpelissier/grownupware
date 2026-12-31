import pytest
from paradox.config import config as cfg

from grownupware import config_file

CONF = """\
# My panel
CONNECTION_TYPE = 'IP'
IP_CONNECTION_HOST = '127.0.0.1'  # the bridge
IP_CONNECTION_PORT = 16638
IP_CONNECTION_BARE = True
PASSWORD = 'admin'
"""


@pytest.fixture
def conf(tmp_path):
    file = tmp_path / "pai.conf"
    file.write_text(CONF, encoding="utf-8")
    cfg.load(str(file))
    config_file.apply_overrides()
    return file


def convert(key, raw):
    return config_file.convert(config_file.FIELDS_BY_KEY[key], raw)


def test_convert():
    assert convert("IP_CONNECTION_PORT", "10000") == 10000
    assert convert("IO_TIMEOUT", "0.5") == 0.5
    assert convert("PASSWORD", "") is None
    assert convert("SERIAL_PROTOCOL", "") is None


@pytest.mark.parametrize("raw", ["", None, "1.5", "abc"])
def test_convert_rejects_bad_integer(raw):
    with pytest.raises(ValueError):
        convert("IP_CONNECTION_PORT", raw)


def test_unchanged_form_does_not_write(conf):
    assert config_file.save(config_file.current_values()) == {}
    assert conf.read_text(encoding="utf-8") == CONF
    assert not (conf.parent / "pai.conf.bak").exists()


def test_save_keeps_layout_and_backup(conf):
    form = config_file.current_values()
    form["IP_CONNECTION_HOST"] = "10.0.0.2"
    form["IO_TIMEOUT"] = 3.5

    assert config_file.save(form) == {
        "IP_CONNECTION_HOST": "10.0.0.2",
        "IO_TIMEOUT": 3.5,
    }
    assert conf.read_text(encoding="utf-8") == (
        CONF.replace("'127.0.0.1'", "'10.0.0.2'")
        + "\n# Set by grownupware\nIO_TIMEOUT = 3.5\n"
    )
    assert (conf.parent / "pai.conf.bak").read_text(encoding="utf-8") == CONF
    assert cfg.IP_CONNECTION_HOST == "10.0.0.2"
    assert cfg.MQTT_ENABLE is False


def test_save_refuses_invalid_value(conf):
    with pytest.raises(ValueError):
        config_file.save({"CONNECTION_TYPE": "Pigeon"})
    assert conf.read_text(encoding="utf-8") == CONF


def test_replaces_multiline_and_last_assignment():
    text = "A = 1\nB = [\n  1,\n  2,\n]\nA = 'é'; C = 3\n"
    assert config_file._python_text(text, {"A": 5, "B": [3]}) == (
        "A = 1\nB = [3]\nA = 5; C = 3\n"
    )
