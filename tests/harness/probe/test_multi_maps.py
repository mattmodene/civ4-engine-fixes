"""multi_maps: the in-game size switch and the checked save, against a fake console. No game, no launch."""
import spike as s
import multi_maps as m


class FakeRepl:
    timeout = 5.0

    def __init__(self, env_answer=None, probe=None, save=(0, "saved"), rc=0):
        self.env_answer, self._probe, self._save, self.rc = env_answer, probe, save, rc
        self.requests, self.saved = [], []

    def request(self, code, *, timeout=None, budget=None, write=False):
        self.requests.append(("--write",) if write else ())
        answer = self.env_answer or code.split("= '")[1].split("'")[0]
        return self.rc, f"size={answer}\n", ""

    def probe(self):
        return self._probe

    def save_game(self, win):
        self.saved.append(win)
        return self._save


def test_set_size_code_is_a_plain_environment_write():
    code = m.set_size_code((232, 208))
    assert "os.environ['SIZEPROBE_PLOTS'] = '232x208'" in code and "print('size=%s'" in code
    compile(code, "<req>", "exec")


def test_set_size_reads_it_back_and_uses_write_mode():
    r = FakeRepl()
    assert m.set_size(r, (128, 300)) is None
    assert "--write" in r.requests[0]


def test_set_size_reports_a_value_that_did_not_take_and_a_failed_request():
    assert "not 128x300" in m.set_size(FakeRepl(env_answer="232x208"), (128, 300))
    assert "did not run" in m.set_size(FakeRepl(rc=3), (128, 300))


def test_save_checked_saves_only_the_right_size(tmp_path):
    target = tmp_path / "n.CivBeyondSwordSave"
    wrong = FakeRepl(probe={"grid_w": 96, "grid_h": 136})
    assert "not the requested 232x208" in m.save_checked(wrong, "n", (232, 208), target, "C:\\n", sleep=lambda x: None)
    assert wrong.saved == []


def test_save_checked_never_overwrites(tmp_path):
    target = tmp_path / "n.CivBeyondSwordSave"
    target.write_bytes(b"x")
    r = FakeRepl(probe={"grid_w": 232, "grid_h": 208})
    assert "exists" in m.save_checked(r, "n", (232, 208), target, "C:\\n", sleep=lambda x: None)
    assert r.saved == [] and target.read_bytes() == b"x"


def test_save_checked_waits_for_the_file_and_times_out_without_it(tmp_path, monkeypatch):
    target = tmp_path / "n.CivBeyondSwordSave"
    r = FakeRepl(probe={"grid_w": 232, "grid_h": 208})
    monkeypatch.setattr(m.L, "stable_file", lambda p, *a, **k: False)
    why = m.save_checked(r, "n", (232, 208), target, "C:\\n", timeout=4, poll=2, sleep=lambda x: None)
    assert "did not appear" in why and r.saved == ["C:\\n"]
    monkeypatch.setattr(m.L, "stable_file", lambda p, *a, **k: True)
    r2 = FakeRepl(probe={"grid_w": 232, "grid_h": 208})
    assert m.save_checked(r2, "n", (232, 208), tmp_path / "o.CivBeyondSwordSave", "C:\\o", sleep=lambda x: None) is None


def test_a_refused_save_is_reported(tmp_path):
    r = FakeRepl(probe={"grid_w": 232, "grid_h": 208}, save=(0, "exists"))
    assert "did not save" in m.save_checked(r, "n", (232, 208), tmp_path / "n.x", "C:\\n", sleep=lambda x: None)


def test_a_bad_size_is_a_usage_error_before_the_game_is_asked(capsys):
    assert m.main(["set-size", "230x208"]) != s.EXIT_OK
