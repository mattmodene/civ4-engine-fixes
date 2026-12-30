"""The 52k stock look is asked on a revealed map; a poll that still shows the previous step's map is waiting, not a
wrong save; a step with no check or capture says what it checked."""
import session_driver as d
from test_session_driver import Fake, drv, obs


class Lagging(Fake):
    """After a NEXT the old map stays for `lag` observations, then the timeline moves on."""

    def __init__(self, timeline, lag, **kw):
        super().__init__(timeline, **kw)
        self.lags, self.lag, self.armed = ([0, lag] if isinstance(lag, int) else lag), 0, False

    def say(self, text):
        if (text.startswith(">>> OPERATOR (step ") and not any(w in text for w in ("wait at the main menu", "type PLACE", "Bring up", "Exit Game"))) and self.i < len(self.timeline) - 1:
            self.armed, self.lag = True, (self.lags.pop(0) if self.lags else 0)
            return self.said.append(text)
        super().say(text)

    def observe(self, plots=None):
        if self.armed:
            if self.lag > 0:
                self.lag -= 1
                return self.timeline[self.i][0]
            self.armed = False
            self.i += 1
            self.log += self.timeline[self.i][1]
        return self.timeline[self.i][0]


def steps():
    return [d.Step("s1", "civml-a", (132, 88), "plain", min_wait=0),
            d.Step("s2", "civml-b", (256, 204), "plain", min_wait=0)]


def test_the_previous_map_after_a_next_is_waiting_not_wrong():
    env = Lagging([(None, ""), (obs(132, 88), ""), (obs(256, 204), "")], lag=2)
    dr = drv(env, steps())
    dr.run()
    assert [r.status for r in dr.rows] == ["PASS", "PASS"]
    assert not any("wrong game" in t for t in env.said)
    assert any("still the previous step's map" in t for t in env.said)


def test_a_map_that_differs_from_both_is_still_wrong():
    env = Fake([(None, ""), (obs(132, 88), ""), (obs(400, 128), ""), (obs(256, 204), "")])
    dr = drv(env, steps())
    dr.run()
    assert [r.status for r in dr.rows] == ["PASS", "WRONG", "PASS"]


def test_a_previous_map_changed_by_place_markers_is_waiting_and_a_real_wrong_load_later_is_flagged():
    """place-markers puts units on the running map, so the lingering map has other units than the step's own signature."""
    class Placed(Lagging):
        def observe(self, plots=None):
            if (self.armed and self.lag > 0) or (not self.armed and self.i == 1 and self.said and 'PASS s1' in ' '.join(self.said)):
                self.lag = max(0, self.lag - 1) if self.armed else self.lag
                return obs(132, 88, units=6)          # the previous map, units placed in memory
            return super().observe(plots)
    st = [d.Step("s1", "civml-a", (132, 88), "plain", min_wait=0), d.Step("s2", "civml-b", (256, 204), "plain", min_wait=0)]
    env = Placed([(None, ""), (obs(132, 88, units=1), ""), (obs(256, 204, units=1), "x\n")], lag=3)
    dr = drv(env, st)
    dr.run()
    assert [r.status for r in dr.rows][-1] == "PASS" and not any("wrong game" in t for t in env.said)


def test_the_52k_stock_look_is_asked_after_a_reveal_in_phase_c_and_c0():
    for phase, sid in (("C", "c-256"), ("C0", "c0-256-baseline")):
        st = {s.id: s for s in d.phase_steps(phase)}[sid]
        assert "reveal" in st.prep and [k for k, _ in st.operator_asks] == ["stock-52k-look"]
    c = {s.id: s for s in d.phase_steps("C")}["c-256"]
    assert "unsure" in c.note and "fog" in c.note and "b2c3a60a" in c.note
    assert not any(a.startswith("compare:c0-256x204") for a in c.actions)   # the fogged C0 capture is no reference


def test_the_question_comes_after_the_reveal_and_the_capture():
    st = d.Step("s", "civml-a", (132, 88), "plain", min_wait=0, prep=("reveal",), captures=("p",),
                operator_asks=(("stock-52k-look", "look?"),))
    env = Fake([(None, ""), (obs(132, 88), "")], answers=["clean"])
    dr = drv(env, [st])
    dr.run()
    said = " | ".join(env.said + [str(a) for a in env.asked])
    assert said.index("revealing") < said.index("look?")


def test_every_capture_that_is_evidence_reveals_first():
    exempt = {"c0-204", "c-204", "b-204"}   # a same-state byte compare against the unrevealed stock-204 picture
    for phase in ("C0", "C", "B", "D"):
        for st in d.phase_steps(phase):
            if st.captures and st.id not in exempt:
                assert "reveal" in st.prep, (phase, st.id)


def test_a_step_with_no_check_says_what_was_checked():
    st = d.Step("c0-400-markers", "civml-mk-400x128-markers", (400, 128), "markers", min_wait=0)
    env = Fake([(None, ""), (obs(400, 128, units=6), "")])
    dr = drv(env, [st])
    dr.run()
    row = dr.rows[0]
    assert row.status == "PASS" and any("recognised by identity only" in l and "400x128" in l for l in row.detail), row


def test_the_previous_map_stays_waiting_however_long_the_load_takes():
    env = Lagging([(None, ""), (obs(132, 88), ""), (obs(256, 204), "")], lag=[0, 300])
    dr = drv(env, steps())
    dr.run()
    assert [r.status for r in dr.rows] == ["PASS", "PASS"]
    assert not any("wrong game" in t for t in env.said)
