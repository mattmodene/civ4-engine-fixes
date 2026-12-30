# cmlspike test stub (the pack spikes SP-1..SP-3). Throwaway TEMPLATE: `harness/pack_stubs.py` substitutes TAG and MODE and
# places the result, ledgered, under a game or mod map folder; the file itself is never installed as it stands.
# Python 2.4 syntax (the game runs it; `make check-py24`). Its lines are `[cmlspike] <tag> <what> t=<epoch>`, read by pack_results.py.
from CvPythonExtensions import *
import os
import sys
import time

TAG = "@TAG@"
MODE = "@MODE@"


def _log(msg):
	try:
		print("[cmlspike] %s %s t=%.3f" % (TAG, msg, time.time()))
	except:
		pass


def _civ4ml():
	try:
		import civ4ml
		s = "yes"
		try:
			s = s + " target=" + str(civ4ml.target())
		except:
			s = s + " target=<%s>" % (sys.exc_info()[1],)
		return s
	except:
		return "no(%s)" % (sys.exc_info()[1],)


_cwd = "?"
try:
	_cwd = os.getcwd()
except:
	pass
_f = globals().get("__file__", "<none>")
_log("import name=%r file=%r cwd=%r civ4ml=%s" % (__name__, _f, _cwd, _civ4ml()))


def _modprobe():
	# Which names in the stock Python API mention a mod (dir only; nothing is called here).
	try:
		import CvPythonExtensions
		hits = []
		for cname in dir(CvPythonExtensions):
			if not cname.startswith("Cy"):
				continue
			try:
				members = dir(getattr(CvPythonExtensions, cname))
			except:
				continue
			for m in members:
				if m.lower().find("mod") >= 0 and not m.startswith("__"):
					hits.append(cname + "." + m)
		_log("modprobe names=%s" % (",".join(hits),))
	except:
		_log("modprobe failed %s" % (sys.exc_info()[1],))
	# Two zero-argument getters that may exist; each guarded.
	for expr in ("CyGame().getModName()", "CyGlobalContext().getModName()", "CyGame().isModName()",
			"CyUserProfile().getModName()"):
		try:
			_log("modcall %s -> %r" % (expr, eval(expr)))
		except:
			_log("modcall %s -> exc %s" % (expr, sys.exc_info()[1]))


if MODE == "raise":
	_log("raising at import now")
	raise RuntimeError("cmlspike deliberate import failure")

if MODE == "modprobe":
	_modprobe()


def getDescription():
	_log("getDescription civ4ml=%s" % (_civ4ml(),))
	return "cmlspike " + TAG


def isAdvancedMap():
	_log("isAdvancedMap")
	return 0


# There is no mod-path getter here, on purpose: a PublicMaps stub that defined one was only ever asked that and never listed
# (inferred; see tests/harness/test_pack_spikes.py). The stock map scripts and the pack template do not define one.


def isClimateMap():
	_log("isClimateMap")
	return 1


def isSeaLevelMap():
	_log("isSeaLevelMap")
	return 1


def getNumCustomMapOptions():
	_log("getNumCustomMapOptions civ4ml=%s" % (_civ4ml(),))
	if MODE in ("hidden", "hook"):
		return 2
	return 0


def getNumHiddenCustomMapOptions():
	_log("getNumHiddenCustomMapOptions")
	if MODE in ("hidden", "hook"):
		return 1
	return 0


def getCustomMapOptionName(argsList):
	_log("getCustomMapOptionName %r" % (argsList,))
	if argsList[0] == 0:
		return u"cmlspike visible option"
	return u"cmlspike HIDDEN option"


def getNumCustomMapOptionValues(argsList):
	_log("getNumCustomMapOptionValues %r" % (argsList,))
	return 2


def getCustomMapOptionDescAt(argsList):
	_log("getCustomMapOptionDescAt %r" % (argsList,))
	return u"value %d" % (argsList[1],)


def getCustomMapOptionDefault(argsList):
	_log("getCustomMapOptionDefault %r" % (argsList,))
	if argsList[0] == 1:
		return 1
	return 0


def isRandomCustomMapOption(argsList):
	_log("isRandomCustomMapOption %r" % (argsList,))
	return 0


def _default(name):
	def f(*args):
		_log("call %s args=%r" % (name, args))
		CyPythonMgr().allowDefaultImpl()
	return f


# Every other function of the map-script interface (CvMapScriptInterface.py) logs its call and lets the engine use
# its default. Used by the load-log stub of SP-2; harmless in the others (they are never chosen for a game).
for _n in ("getWrapX", "getWrapY", "getTopLatitude", "getBottomLatitude", "isBonusIgnoreLatitude", "getGridSize",
		"generateRandomMap", "generateTerrain", "generatePlotTypes", "beforeInit", "beforeGeneration", "addRivers",
		"getRiverStartCardinalDirection", "getRiverAltitude", "addLakes", "addFeatures", "addBonuses", "addBonusType",
		"canPlaceBonusAt", "addGoodies", "canPlaceGoodyAt", "afterGeneration", "minStartingDistanceModifier",
		"assignStartingPlots", "findStartingArea", "findStartingPlot", "normalizeStartingPlotLocations",
		"normalizeAddRiver", "normalizeRemovePeaks", "normalizeAddLakes", "normalizeRemoveBadFeatures",
		"normalizeRemoveBadTerrain", "normalizeAddFoodBonuses", "normalizeAddGoodTerrain", "normalizeAddExtras",
		"startHumansOnSameTile"):
	globals()[_n] = _default(_n)


# MODE "hook" (the load-time hook spike, PACK-001 Open Question 7 and PACK-002 Open Question 1): the stub carries the pack's pattern in
# miniature. One hidden option (index 1, default 1) selects the latitude band that getTopLatitude and getBottomLatitude answer: option 0
# gives 30 degrees, option 1 gives 50, so a non-default value is told from the default by the answer, and the answer from the stock
# game's 90 degrees. Each call logs the option value it READ from the game (CyMap().getCustomMapOption), which is what the spike asks:
# is a hidden option's value stored in a stock save and read back by a hook after a load. Python 2.4 has no conditional expression.
def _hook_option():
	# The value is a field of the hook line (`opt=<value> ret=<n>`, read by pack_spikes.HOOK_LINE as one word): an option the game cannot
	# read is `unreadable(<error text with its whitespace made into _>)`, so the line still parses and the failure is the answer.
	try:
		return CyMap().getCustomMapOption(1)
	except:
		return "unreadable(%s)" % ("_".join(str(sys.exc_info()[1]).split()) or "no-text",)


def _hook_band():
	o = _hook_option()
	if o == 0:
		return 30
	if o == 1:
		return 50
	return 90


if MODE == "hook":
	def getTopLatitude():
		_log("hook getTopLatitude opt=%s ret=%d" % (_hook_option(), _hook_band()))
		return _hook_band()

	def getBottomLatitude():
		_log("hook getBottomLatitude opt=%s ret=%d" % (_hook_option(), -_hook_band()))
		return -_hook_band()
