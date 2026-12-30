# The in-game half of harness/popups.py (AUT-003 decision 11): the popup policy of one test run, sent through AgentRepl as a WRITE request. PARAMS: action
# ('apply' or 'status' or 'disarm'), run (the run's id), keep (kinds left alone), lease (seconds the policy lasts without another apply).
# Everything it changes is in memory or in the run's own game, and is put back by 'disarm' or when the lease runs out; a load or a new game ends it at once. Its state lives in the module
# `civ4_popup_policy` in sys.modules, so it outlives the request's namespace. Python 2.4 syntax. Output lines, one fact each:
#   popups_refused=<why>   popups_kind=<kind> <on|kept|failed: why>   popups_log=<kind>|<choice>|<detail>   popups_blocker=<what>   popups_ok=1
import sys
import time

STATE_NAME = 'civ4_popup_policy'
KINDS = ('events', 'city_names', 'city_capture', 'python_popups', 'screens', 'great_person', 'research', 'production', 'diplomacy')
CITY_METHOD = '_CvEventManager__eventEditCityNameBegin'
SCREEN_FUNCTIONS = ('showDawnOfMan', 'showTechSplash', 'showWonderMovie', 'showEraMovie', 'showSpaceShip', 'showVictoryMovie')
SCREEN_IDS = ('DAWN_OF_MAN', 'TECH_SPLASH', 'DOMESTIC_ADVISOR', 'MILITARY_ADVISOR', 'ESPIONAGE_ADVISOR', 'CORPORATION_SCREEN', 'INFO_SCREEN',
              'VICTORY_SCREEN', 'INTRO_MOVIE_SCREEN', 'SPACE_SHIP_SCREEN', 'ERA_MOVIE_SCREEN', 'TECH_CHOOSER')


def state():
    return sys.modules.get(STATE_NAME)


def new_state(run):
    st = type(sys)(STATE_NAME)
    st.run = run
    st.armed = False
    st.expires = 0.0
    st.keep = []
    st.log = []
    st.undo = {}          # kind -> list of (object, attribute, original) or ('option', id, value) or ('automated', city id)
    st.kinds = {}
    st.diplomacy_open = False
    st.pass_through = False
    st.handler = None
    sys.modules[STATE_NAME] = st
    return st


def active(kind):
    """Whether the policy still acts on this kind: armed, not expired, not kept."""
    st = sys.modules.get('civ4_popup_policy')
    return st is not None and st.armed and time.clock() < st.expires and kind not in st.keep


def note(kind, choice, detail):
    st = sys.modules['civ4_popup_policy']
    line = '%s|%s|%s' % (kind, choice, one_line(detail))
    st.log.append(line)
    del st.log[:-200]
    try:
        sys.stdout.write('AgentRepl popups: %s\n' % line)
    except Exception:
        pass


def one_line(text):
    try:
        text = str(text)
    except Exception:
        text = repr(text)
    return ' '.join(text.replace('|', '/').split())[:160]


def caller():
    """'module.function' of the game's script that raised a popup."""
    try:
        frame = sys._getframe(2)
        name = frame.f_code.co_filename.replace('\\', '/').split('/')[-1]
        return '%s:%s' % (name, frame.f_code.co_name)
    except Exception:
        return '?'


def patch(kind, owner, attr, replacement):
    """Replace owner.attr once, remembering the original for restore()."""
    st = state()
    done = st.undo.setdefault(kind, [])
    for entry in done:
        if entry[0] == 'attr' and entry[1] is owner and entry[2] == attr:
            return
    original = owner.__dict__[attr]
    done.append(('attr', owner, attr, original))
    setattr(owner, attr, replacement(original))


def set_game_option(kind, game, option):
    st = state()
    done = st.undo.setdefault(kind, [])
    if not [e for e in done if e[0] == 'option' and e[1] == option]:
        done.append(('option', option, game.isOption(option)))
        note(kind, 'game option on', option)
    game.setOption(option, True)
    if not game.isOption(option):
        raise ValueError('the game option did not take')


# ---------------------------------------------------------------------------------------------------------------- the kinds
def kind_events():
    from CvPythonExtensions import CyGlobalContext, GameOptionTypes
    set_game_option('events', CyGlobalContext().getGame(), GameOptionTypes.GAMEOPTION_NO_EVENTS)


def kind_city_capture():
    from CvPythonExtensions import CyGlobalContext, GameOptionTypes
    set_game_option('city_capture', CyGlobalContext().getGame(), GameOptionTypes.GAMEOPTION_NO_CITY_RAZING)


def kind_city_names():
    import CvEventManager

    def make(original):
        def city_name(self, argsList):
            city, rename = argsList
            st = sys.modules.get('civ4_popup_policy')
            if active('city_names') and not rename:
                note('city_names', 'default name kept', city.getName())
                return None
            if st is not None:
                st.pass_through = True     # a kept or a player-asked naming popup is not the python_popups kind's to drop
            try:
                return original(self, argsList)
            finally:
                if st is not None:
                    st.pass_through = False
        return city_name
    patch('city_names', CvEventManager.CvEventManager, CITY_METHOD, make)


def kind_python_popups():
    from CvPythonExtensions import CyPopup, CyPopupInfo

    def make_launch(original):
        def launch(self, *args):
            st = sys.modules.get('civ4_popup_policy')
            if active('python_popups') and not st.pass_through:
                note('python_popups', 'not shown', 'CyPopup from ' + caller())
                return None
            return original(self, *args)
        return launch

    def make_add(original):
        def addPopup(self, *args):
            if active('python_popups'):
                try:
                    text = self.getText()
                except Exception:
                    text = ''
                note('python_popups', 'not shown', 'CyPopupInfo from %s %s' % (caller(), text))
                return None
            return original(self, *args)
        return addPopup
    patch('python_popups', CyPopup, 'launch', make_launch)
    patch('python_popups', CyPopupInfo, 'addPopup', make_add)


def kind_screens():
    import CvScreensInterface

    def maker(name):
        def make(original):
            def show(*args):
                if active('screens'):
                    note('screens', 'not shown', name)
                    return None
                return original(*args)
            return show
        return make
    for name in SCREEN_FUNCTIONS:
        if name in CvScreensInterface.__dict__:
            patch('screens', CvScreensInterface, name, maker(name))


def kind_great_person():
    import BugEventManager
    handlers = BugEventManager.g_eventManager.EventHandlerMap['greatPersonBorn']
    st = state()
    if st.undo.get('great_person'):
        return
    for i in range(len(handlers)):
        original = handlers[i]
        if getattr(original, '__module__', '') == 'GreatPersonBornDisplay':
            def born(argsList, original=original):
                if active('great_person'):
                    note('great_person', 'not shown', 'the Great Person display')
                    return None
                return original(argsList)
            handlers[i] = born
            st.undo.setdefault('great_person', []).append(('item', handlers, i, original))


def kind_research():
    from CvPythonExtensions import CyGlobalContext
    gc = CyGlobalContext()
    game = gc.getGame()
    player = gc.getPlayer(game.getActivePlayer())
    if player.getCurrentResearch() != -1:
        return
    team = gc.getTeam(game.getActiveTeam())
    best = None
    for i in range(gc.getNumTechInfos()):
        # not one that gives a free technology to who has it first: that brings a choice popup of its own
        if player.canResearch(i, True, True) and not gc.getTechInfo(i).getFirstFreeTechs():
            found = (team.getResearchCost(i), -i)
            if best is None or found > best:
                best = found
    if best is None:
        return
    player.pushResearch(-best[1], False)
    note('research', 'dearest technology that can start queued', gc.getTechInfo(-best[1]).getType())


def cities():
    from CvPythonExtensions import CyGlobalContext
    gc = CyGlobalContext()
    player = gc.getPlayer(gc.getGame().getActivePlayer())
    got = player.firstCity(False)
    while got[0] is not None:
        yield got[0]
        got = player.nextCity(got[1], False)


def kind_production():
    st = state()
    done = st.undo.setdefault('production', [])
    for city in cities():
        if city.getOrderQueueLength() == 0 and not city.isProductionAutomated():
            city.setProductionAutomated(True)
            done.append(('automated', city.getID()))
            note('production', 'production automated', city.getName())


def kind_diplomacy():
    import CvDiplomacy

    def make(original):
        def setAIComment(self, eComment, *args):
            result = original(self, eComment, *args)
            st = sys.modules.get('civ4_popup_policy')
            if active('diplomacy'):
                st.diplomacy_open = True
            return result
        return setAIComment
    patch('diplomacy', CvDiplomacy.CvDiplomacy, 'setAIComment', make)


# ---------------------------------------------------------------------------------------------------------------- running it
def tick(argsList=None):
    """BUG gameUpdate handler: answers an open diplomacy screen, and puts everything back once the lease has run out."""
    try:
        st = sys.modules.get('civ4_popup_policy')
        if st is None or not st.armed:
            return
        if time.clock() >= st.expires:
            restore('the lease ran out')
            return
        if st.diplomacy_open:
            st.diplomacy_open = False
            from CvPythonExtensions import CyDiplomacy
            CyDiplomacy().closeScreen()
            note('diplomacy', 'screen closed, nothing accepted', 'CyDiplomacy().closeScreen()')
    except Exception:
        pass


def other_game(argsList=None):
    """BUG OnLoad and GameStart handler: another game is up now (a save carries its own options and cities), so the policy ends and writes
    nothing of the earlier game's into this one; only the wrapped functions are put back. The driver's next apply arms it again."""
    try:
        st = sys.modules.get('civ4_popup_policy')
        if st is None or not st.armed:
            return
        for kind in st.undo.keys():
            st.undo[kind] = [e for e in st.undo[kind] if e[0] in ('attr', 'item')]
        restore('another game was loaded or started')
    except Exception:
        pass


def restore(why):
    from CvPythonExtensions import CyGlobalContext
    st = state()
    if st is None or not st.armed:
        return
    st.armed = False
    st.diplomacy_open = False
    game = CyGlobalContext().getGame()
    for kind in st.undo.keys():
        for entry in st.undo[kind]:
            try:
                if entry[0] == 'attr':
                    setattr(entry[1], entry[2], entry[3])
                elif entry[0] == 'item':
                    entry[1][entry[2]] = entry[3]
                elif entry[0] == 'option':
                    game.setOption(entry[1], entry[2])
                elif entry[0] == 'automated':
                    for city in cities():
                        if city.getID() == entry[1]:
                            city.setProductionAutomated(False)
            except Exception:
                note(kind, 'NOT put back', sys.exc_info()[1])
    st.undo = {}
    note('policy', 'ended', why)


def install_handlers(st):
    if st.handler is not None:
        return
    try:
        import BugEventManager
        add = BugEventManager.g_eventManager.addEventHandler
        add('OnLoad', other_game)
        add('GameStart', other_game)
        add('gameUpdate', tick)
        st.handler = tick
    except Exception:
        note('policy', 'no event handler', sys.exc_info()[1])


def blockers():
    """What of the game's state still asks for a choice or covers the screen, named."""
    out = []
    try:
        from CvPythonExtensions import CyGlobalContext, CyInterface
        gc = CyGlobalContext()
        if gc.getPlayer(gc.getGame().getActivePlayer()).getCurrentResearch() == -1:
            out.append('no research queued')
        for city in cities():
            if city.getOrderQueueLength() == 0 and not city.isProductionAutomated():
                out.append('city without production: %s' % one_line(city.getName()))
        import CvScreensInterface
        for name in SCREEN_IDS:
            sid = getattr(CvScreensInterface, name, None)
            # screen id 0 (the domestic advisor) is shared with other screen objects: its answer alone means nothing
            if sid is not None and sid != 0 and CyInterface().isScreenUp(sid):
                out.append('screen up: %s' % name)
    except Exception:
        out.append('blockers not readable: %s' % one_line(sys.exc_info()[1]))
    return out


def apply_policy(run, keep, lease):
    from CvPythonExtensions import CyGlobalContext
    game = CyGlobalContext().getGame()
    if game.isNetworkMultiPlayer() or game.isHotSeat() or game.isPbem():
        print('popups_refused=not a single player game')
        return
    st = state()
    if st is not None and st.armed and st.run != run and time.clock() < st.expires:
        print('popups_refused=armed by another run (%s)' % one_line(st.run))
        return
    if st is not None and st.run != run:
        restore('another run took over')
        st = None
    if st is None:
        st = new_state(run)
    st.keep = list(keep)
    st.expires = time.clock() + lease
    st.armed = True
    install_handlers(st)
    for kind in KINDS:
        # the naming wrapper is installed even when the kind is kept: it is what lets the naming popup past the python_popups kind
        if kind in st.keep and kind != 'city_names':
            st.kinds[kind] = 'kept'
            continue
        try:
            globals()['kind_' + kind]()
            st.kinds[kind] = 'on'
            if kind in st.keep:
                st.kinds[kind] = 'kept'
        except Exception:
            st.kinds[kind] = 'failed: %s' % one_line(sys.exc_info()[1])


def report():
    st = state()
    if st is None:
        return
    for kind in KINDS:
        if kind in st.kinds:
            print('popups_kind=%s %s' % (kind, st.kinds[kind]))
    for line in st.log:
        print('popups_log=%s' % line)
    st.log = []


def main(params):
    action = params['action']
    if action == 'apply':
        apply_policy(params['run'], params['keep'], params['lease'])
    elif action == 'disarm':
        if state() is not None and state().run == params['run']:
            restore('the run ended it')
    report()
    for what in blockers():
        print('popups_blocker=%s' % what)
    print('popups_ok=1')


main(PARAMS)
