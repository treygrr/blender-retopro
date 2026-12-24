# SPDX-License-Identifier: GPL-3.0-or-later
"""Base class and helpers for tests inside Blender (ARCHITECTURE section 12.2).

    from harness import RetoProTest, addon_module
    import assets

    class SourceTest(RetoProTest):
        def test_something(self):
            obj = assets.to_object('Head', *assets.blob())
            self.pick_source(obj)
            ...

`addon_module('uv.api')` gives a module of the enabled addon. Headless Blender dispatches no events and draws nothing:
`run_modal` and `draw_wizard` call the Python functions with stand-ins, which is not proof that a window works.
"""
from __future__ import annotations

import contextlib
import hashlib
import importlib
import json
import os
import re
import shutil
import sys
import tempfile
import time
import types
import unittest
from typing import Any, Callable, Iterable, NamedTuple

import bpy
import numpy as np

import assets

FAKE_ENGINE = os.path.join(assets.TESTS, 'fake_engine.py')
RESTORED = ('RETOPRO_ENGINE_CMD', 'RETOPRO_ENGINE_HARD_CMD', 'RETOPRO_FAKE_MODE', 'RETOPRO_FAKE_SECONDS',
            'RETOPRO_FAKE_STDERR', 'RETOPRO_FAKE_WARNINGS', 'RETOPRO_KEEP_JOBS')         # environment variables that a test may change
# The two engines, by the name of their guides core: file in bin/<platform>/, and the variable with which the addon is
# told to start something else in its place.
ENGINES = {'organic': ('retopro-engine', 'RETOPRO_ENGINE_CMD'), 'hard': ('retopro-engine-hard', 'RETOPRO_ENGINE_HARD_CMD')}


# -- lookups ---------------------------------------------------------------------------------------------------------

def addon_module(name: str = '') -> types.ModuleType:
    """A module of the enabled addon: `addon_module('core.scene')`; without a name the addon itself."""
    return importlib.import_module(assets.PACKAGE + ('.' + name if name else ''))


def python_executable() -> str:
    """Blender's own Python, which has numpy."""
    if os.path.basename(sys.executable).lower().startswith('python'):
        return sys.executable
    for name in ('bin/python3', f'bin/python{sys.version_info.major}.{sys.version_info.minor}', 'bin/python.exe',
                 'python.exe'):
        path = os.path.join(sys.prefix, name)
        if os.path.isfile(path):
            return path
    raise unittest.SkipTest("Blender's Python executable was not found")


def _named_engine(core: str) -> str:
    """RETOPRO_TEST_ENGINE when it stands for the engine with this core, else ''. tests/run.py names the core in
    RETOPRO_TEST_CORE; without that the engine is taken for the organic one."""
    return (os.environ.get('RETOPRO_TEST_ENGINE') or '') if (os.environ.get('RETOPRO_TEST_CORE') or 'organic') == core \
        else ''


def engine_binary(core: str | None = None) -> str | None:
    """RETOPRO_TEST_ENGINE, or else the installed engine of this platform; None when there is none.

    There are two engines, one per guides core. `engine_binary('organic')` and `engine_binary('hard')` give the one
    with that core: RETOPRO_TEST_ENGINE when it stands for it (see `_named_engine`), or else the installed one."""
    path = os.environ.get('RETOPRO_TEST_ENGINE') if core is None else _named_engine(core)
    if not path:
        folder = {'darwin': 'macos', 'win32': 'windows-x64'}.get(sys.platform, 'linux-x64')
        name = ENGINES[core or 'organic'][0] + ('.exe' if sys.platform == 'win32' else '')
        path = os.path.join(assets.addon_dir(), 'bin', folder, name)
    return os.path.abspath(path) if os.path.isfile(path) else None


def core_driver() -> str | None:
    """The core-only driver in RETOPRO_TEST_DRIVER; None when unset."""
    path = os.environ.get('RETOPRO_TEST_DRIVER')
    return os.path.abspath(path) if path and os.path.isfile(path) else None


def dump(struct, *, skip: Callable[[str, Any], bool] = lambda path, value: False, path: str = '',
         depth: int = 8) -> dict[str, str]:
    """All values below a Blender struct as {path: text}. Data-blocks are only named, not entered."""
    out: dict[str, str] = {}
    for prop in struct.bl_rna.properties:
        if prop.identifier == 'rna_type':
            continue
        here = f'{path}.{prop.identifier}'
        try:
            value = getattr(struct, prop.identifier)
        except Exception as ex:                # noqa: BLE001 - some properties cannot be read in every state
            out[here] = f'unreadable: {type(ex).__name__}'
            continue
        if skip(here, value):
            continue
        if prop.type == 'COLLECTION':
            out[here] = f'{len(value)} items' if not any(skip(here, v) for v in value) else 'items'
            for i, item in enumerate(v for v in value if not skip(here, v)):
                if isinstance(item, bpy.types.ID):
                    out[f'{here}[{i}]'] = repr(item)
                elif depth:
                    out.update(dump(item, skip=skip, path=f'{here}[{i}]', depth=depth - 1))
        elif prop.type == 'POINTER':
            if value is None or isinstance(value, bpy.types.ID) or not depth:
                out[here] = 'None' if value is None else repr(value)
            else:
                out.update(dump(value, skip=skip, path=here, depth=depth - 1))
        elif getattr(prop, 'is_array', False):
            out[here] = repr(np.array(value).tolist())
        else:
            out[here] = repr(value)
    return out


def texel_cover(uv_triangles, resolution: int) -> np.ndarray:
    """(resolution, resolution) int32: how many of the UV triangles (n, 3, 2) have the centre of each texel inside.
    Counted here with plain arithmetic and not with the addon's rasteriser, so that tests which judge a UV map do not
    ask the code they judge. A centre on an edge is inside no triangle, so neighbours never share a texel; more than
    1 is a real overlap."""
    count = np.zeros((resolution, resolution), np.int32)
    for a, b, c in np.asarray(uv_triangles, np.float64).reshape(-1, 3, 2) * resolution:
        low = np.clip(np.floor(np.minimum(np.minimum(a, b), c)).astype(int) - 1, 0, resolution - 1)
        high = np.clip(np.ceil(np.maximum(np.maximum(a, b), c)).astype(int) + 1, 0, resolution - 1)
        x, y = np.meshgrid(np.arange(low[0], high[0] + 1) + .5, np.arange(low[1], high[1] + 1) + .5)
        side = [(v[0] - u[0]) * (y - u[1]) - (v[1] - u[1]) * (x - u[0]) for u, v in ((a, b), (b, c), (c, a))]
        doubled = (b[0] - a[0]) * (c[1] - a[1]) - (b[1] - a[1]) * (c[0] - a[0])
        if doubled == 0:
            continue                           # a triangle without area holds no centre
        inside = np.minimum(np.minimum(side[0], side[1]), side[2]) / doubled > 1e-6
        count[low[1]:high[1] + 1, low[0]:high[0] + 1] += inside
    return count


def _plain_value(value):
    """A custom property as something whose repr shows its content."""
    for convert in ('to_list', 'to_dict'):
        if hasattr(value, convert):
            return getattr(value, convert)()
    return value


_NODE_PARTS = ('.inputs', '.outputs', '.internal_links', '.parent', '.dimensions', '.select', '.location',
               '.location_absolute', '.width', '.height', '.warning_propagation')


def _not_a_setting(path: str, _value) -> bool:
    """For `dump` on a node: sockets are compared by their values elsewhere, and where a node lies is no content."""
    return path.endswith(_NODE_PARTS)


def _pixel_hash(image) -> str:
    try:
        size = image.size[0] * image.size[1] * image.channels
        if not size:
            return 'no pixels'
        pixels = np.empty(size, np.float32)
        image.pixels.foreach_get(pixels)
    except Exception as ex:                    # noqa: BLE001 - an image whose file is gone cannot be read
        return f'unreadable: {type(ex).__name__}'
    return hashlib.blake2b(pixels, digest_size=16).hexdigest()


def _full_shape(obj) -> str:
    """Hash of the vertices that the modifiers of a mesh object give, with Multires at its highest level: the shape
    that a sculpt really has, whatever level the viewport shows. Read with Blender alone. The level is lifted for the
    reading and put back, so the object is the same afterwards."""
    if obj.type != 'MESH':
        return ''
    lifted = [(m, m.levels) for m in obj.modifiers if m.type == 'MULTIRES' and m.levels < m.total_levels]
    try:
        for modifier, _level in lifted:
            modifier.levels = modifier.total_levels
        evaluated = obj.evaluated_get(bpy.context.evaluated_depsgraph_get())
        me = evaluated.to_mesh()
        try:
            co = np.empty(len(me.vertices) * 3, np.float32)
            me.vertices.foreach_get('co', co)
        finally:
            evaluated.to_mesh_clear()
    except Exception as ex:                    # noqa: BLE001 - an object that is in no view layer is not evaluated
        return f'not evaluated: {type(ex).__name__}'
    finally:
        for modifier, level in lifted:
            modifier.levels = level
    return f'{len(co) // 3} vertices {hashlib.blake2b(co, digest_size=16).hexdigest()}'


def _difference(before: dict, after: dict) -> str:
    keys = [k for k in {**before, **after} if before.get(k) != after.get(k)]
    return '\n'.join(f'{k}: {before.get(k)} -> {after.get(k)}' for k in keys[:20])


# -- fake layout -----------------------------------------------------------------------------------------------------

class Drawn(NamedTuple):
    """One call on the layout."""
    call: str                  # UILayout function: 'label', 'operator', 'prop', ...
    what: str                  # operator id, property name, or else the text
    enabled: bool              # False when this layout or one around it is disabled
    text: str
    alert: bool
    args: dict                 # all arguments by name
    props: dict                # operator properties that were set


def texts(items: Iterable[Drawn]) -> list[str]:
    """Every text that would be readable on the screen."""
    return [i.text for i in items if i.text]


def screen_text(items: Iterable[Drawn]) -> str:
    """All texts in one string, so that a sentence can be found although the panel broke it into lines."""
    return re.sub(r'(?<=\w)- ', '-', ' '.join(texts(items)))


class _OperatorProps:
    """What `layout.operator` returns: accepts only properties that the operator has."""

    def __init__(self, name: str, rna, store: dict):
        self.__dict__.update(_name=name, _rna=rna, _store=store)

    def __setattr__(self, key, value):
        if key not in self._rna.properties:
            raise AssertionError(f'operator {self._name} has no property {key!r}')
        _check_value(self._rna.properties[key], value, f'{self._name}.{key}')
        self._store[key] = value

    def __getattr__(self, key):
        if key in self._store:
            return self._store[key]
        if key not in self._rna.properties:
            raise AttributeError(f'operator {self._name} has no property {key!r}')
        return self._rna.properties[key].default


def _check_value(prop, value, where: str) -> None:
    """Reject what Blender would reject."""
    number = isinstance(value, (int, float, np.number, np.bool_))
    if getattr(prop, 'is_array', False):
        return
    if prop.type == 'STRING':
        good = isinstance(value, str)
    elif prop.type == 'BOOLEAN':
        good = number and value in (0, 1)
    elif prop.type == 'INT':
        good = number and not isinstance(value, float)
    elif prop.type == 'FLOAT':
        good = number
    elif prop.type == 'ENUM':
        known = {e.identifier for e in prop.enum_items}
        values = value if isinstance(value, (set, frozenset)) else {value}
        good = all(isinstance(v, str) for v in values) and (not known or values <= known)
    elif prop.type == 'POINTER':
        good = value is not None or not prop.is_required
    else:
        good = True
    if not good:
        raise AssertionError(f'{where}: Blender does not accept {value!r}')


def _operator_rna(name: str):
    module, _, function = name.partition('.')
    try:
        return getattr(getattr(bpy.ops, module), function).get_rna_type()
    except (KeyError, AttributeError):
        raise AssertionError(f'there is no operator {name!r}') from None


# argument that holds a struct -> argument that names one of its properties
_PROPERTY_PAIRS = (('data', 'property'), ('search_data', 'search_property'), ('dataptr', 'propname'),
                   ('active_dataptr', 'active_propname'))


class FakeLayout:
    """Stands in for UILayout: records every call and rejects unknown functions, arguments, icons, operators,
    properties, menus and values, by Blender's own description of UILayout."""
    _RNA = bpy.types.UILayout.bl_rna

    def __init__(self, log: list, parent: 'FakeLayout | None' = None, full_width: bool | None = None):
        self.__dict__.update(_log=log, _parent=parent, _state={},
                             _full_width=parent is None if full_width is None else full_width)

    def __setattr__(self, key, value):
        prop = self._RNA.properties.get(key)
        if prop is None or prop.is_readonly:
            raise AssertionError(f'UILayout has no writable property {key!r}')
        _check_value(prop, value, f'layout.{key}')
        self._state[key] = value

    def _inherited(self, key: str, wanted: bool, default: bool) -> bool:
        layout = self
        while layout is not None:
            if bool(layout._state.get(key, default)) == wanted:
                return True
            layout = layout._parent
        return False

    def __getattr__(self, name):
        if name in self._RNA.properties:
            return self._state.get(name, self._RNA.properties[name].default)
        function = self._RNA.functions.get(name)
        if function is None:
            raise AssertionError(f'UILayout has no function or property {name!r}')
        return lambda *args, **kwargs: self._call(name, function, args, kwargs)

    def _call(self, name, function, args, kwargs):
        inputs = [p for p in function.parameters if not p.is_output]
        required = [p for p in inputs if p.is_required]
        if len(args) > len(required):
            raise AssertionError(f'layout.{name}: only {len(required)} arguments may be given without a name')
        given = {p.identifier: a for p, a in zip(required, args)}
        if set(given) & set(kwargs):
            raise AssertionError(f'layout.{name}: argument given twice')
        given.update(kwargs)
        known = {p.identifier: p for p in inputs}
        for key, value in given.items():
            if key not in known:
                raise AssertionError(f'layout.{name} has no argument {key!r}')
            _check_value(known[key], value, f'layout.{name}({key}=)')
        missing = [p.identifier for p in required if p.identifier not in given]
        if missing:
            raise AssertionError(f'layout.{name}: missing {", ".join(missing)}')
        for data, prop in _PROPERTY_PAIRS:
            if data in given and prop in given and not given[prop].startswith('['):
                if given[prop] not in given[data].bl_rna.properties:
                    raise AssertionError(f'layout.{name}: {given[data].bl_rna.identifier} has no {given[prop]!r}')
        if name == 'prop_enum':
            _check_value(given['data'].bl_rna.properties[given['property']], given['value'], 'layout.prop_enum')
        if name == 'progress' and not 0 <= given.get('factor', 0) <= 1:
            raise AssertionError(f'layout.progress: factor {given["factor"]} is outside 0 to 1')
        if name in ('panel', 'panel_prop') and not self._full_width:
            raise AssertionError(f'layout.{name}: Blender allows it only at the full width of the region, not in a '
                                 'box, row or column. The steps are drawn in a box: use a toggle property instead')
        for key in ('menu', 'panel'):
            if key in known and isinstance(given.get(key), str) and not hasattr(bpy.types, given[key]):
                raise AssertionError(f'layout.{name}: there is no {key} {given[key]!r}')

        props: dict = {}
        result = None
        if 'operator' in given:
            rna = _operator_rna(given['operator'])
            if name == 'operator_menu_enum' and given['property'] not in rna.properties:
                raise AssertionError(f'operator {given["operator"]} has no property {given["property"]!r}')
            result = _OperatorProps(given['operator'], rna, props)
        text = given.get('text')
        if text is None and name == 'prop' and not given.get('icon_only') and not given['property'].startswith('['):
            text = given['data'].bl_rna.properties[given['property']].name
        elif text is None and name == 'operator':
            text = rna.name
        text = text or ''
        what = given.get('operator') or given.get('property') or text
        self._log.append((self, name, what, text, given, props))
        layouts = [p for p in function.parameters if p.is_output and p.type == 'POINTER'
                   and p.fixed_type.identifier == 'UILayout']
        if layouts:
            children = tuple(FakeLayout(self._log, self, p.identifier == 'layout_body') for p in layouts)
            result = children[0] if len(children) == 1 else children
        elif result is None:
            values = [p for p in function.parameters if p.is_output]
            result = {'INT': 0, 'STRING': ''}.get(values[0].type) if values else None
        return result


def collect(log: list) -> list[Drawn]:
    """The recorded calls. `enabled` and `alert` are resolved here because Blender applies them to a whole layout."""
    return [Drawn(name, what, not layout._inherited('enabled', False, True), text,
                  layout._inherited('alert', True, False), given, props)
            for layout, name, what, text, given, props in log]


class _PanelSelf:
    """`self` for a panel's draw function: a layout plus everything the panel class defines."""

    def __init__(self, cls, layout):
        self._cls, self.layout = cls, layout

    def __getattr__(self, name):
        value = getattr(self._cls, name)
        return types.MethodType(value, self) if isinstance(value, types.FunctionType) else value


# -- fake events -----------------------------------------------------------------------------------------------------

def event(kind: str, value: str = 'PRESS', **fields) -> types.SimpleNamespace:
    """A stand-in for bpy.types.Event."""
    base = dict(type=kind, value='NOTHING' if kind == 'TIMER' else value, ctrl=False, shift=False, alt=False,
                oskey=False, is_repeat=False, mouse_x=0, mouse_y=0, mouse_region_x=0, mouse_region_y=0, pressure=1.0,
                is_tablet=False, ascii='', unicode='')
    return types.SimpleNamespace(**{**base, **fields})


class _Proxy:
    def __init__(self, target, **replaced):
        self.__dict__.update(replaced, _target=target)

    def __getattr__(self, name):
        return getattr(self._target() if isinstance(self._target, types.FunctionType) else self._target, name)


# -- base class ------------------------------------------------------------------------------------------------------

class RetoProTest(unittest.TestCase):
    """A clean scene per test. Afterwards no job may run and no job directory may be left."""
    maxDiff = None

    def setUp(self) -> None:
        if assets.PACKAGE not in sys.modules:
            self.skipTest('needs the enabled addon: run it from the addon or e2e suite')
        self._environment = {k: os.environ.get(k) for k in RESTORED}
        self._old_job_dirs = set(self._all_job_dirs())
        self._engine_changed = False
        self._temporary: tempfile.TemporaryDirectory | None = None
        self.reports = ''                      # what the last run_modal showed to the user
        self.addCleanup(self._clean_up)
        # Loads an empty scene but keeps the preferences, and with them the enabled addon.
        bpy.ops.wm.read_homefile(use_factory_startup=True, use_empty=True)

    @property
    def ctx(self) -> bpy.types.Context:
        return bpy.context

    @property
    def settings(self):
        """`context.scene.retopro`."""
        return bpy.context.scene.retopro

    @property
    def runtime(self) -> types.ModuleType:
        return addon_module('core.runtime')

    def tmp(self, name: str = '') -> str:
        """A path in a folder that lives as long as the test. Its name has a space and a non-ASCII letter on purpose."""
        if self._temporary is None:
            self._temporary = tempfile.TemporaryDirectory(prefix='rptest \u00e9 ')
        return os.path.join(self._temporary.name, name) if name else self._temporary.name

    @staticmethod
    def _all_job_dirs() -> list[str]:
        return sorted(d for d in os.listdir(bpy.app.tempdir) if d.startswith('retopro_'))

    def job_dirs(self) -> list[str]:
        """Names of the job directories that this test has created and not removed."""
        return [d for d in self._all_job_dirs() if d not in self._old_job_dirs]

    def _clean_up(self) -> None:
        keep = os.environ.get('RETOPRO_KEEP_JOBS') == '1'
        for name, value in self._environment.items():
            os.environ.pop(name, None)
            if value is not None:
                os.environ[name] = value
        if bpy.context.mode != 'OBJECT':
            bpy.ops.object.mode_set(mode='OBJECT')
        if self._temporary is not None:
            self._temporary.cleanup()
        runtime = self.runtime
        active = runtime.active
        if active is not None:                 # do not let one failure spoil the tests after it
            active.job.cancel()
        runtime.reset()
        if self._engine_changed:
            addon_module('core.engine_client').probe_engine(force=True)
        left = [] if keep else self.job_dirs()
        for name in left:
            shutil.rmtree(os.path.join(bpy.app.tempdir, name), ignore_errors=True)
        self.assertIsNone(active, 'the test left a running job behind')
        self.assertEqual(left, [], 'the test left job directories behind')

    # -- viewport, panel, operators --

    @contextlib.contextmanager
    def viewport(self):
        """Context with a 3D viewport. Yields window, area, region, space and region_3d."""
        import gpu
        gpu.init()                             # background Blender has no GPU context until asked
        with self._view_override() as view:
            view.region_3d.update()
            yield view

    @contextlib.contextmanager
    def _view_override(self, region_type: str = 'WINDOW'):
        window = bpy.context.window_manager.windows[0]
        area = next(a for a in window.screen.areas if a.type == 'VIEW_3D')
        region = next(r for r in area.regions if r.type == region_type)
        space = area.spaces.active
        with bpy.context.temp_override(window=window, area=area, region=region):
            yield types.SimpleNamespace(window=window, area=area, region=region, space=space,
                                        region_3d=space.region_3d)

    def draw_wizard(self) -> list[Drawn]:
        """Run the wizard panel on a FakeLayout. Fails on anything Blender would reject and when a setting changed."""
        cls = bpy.types.RETOPRO_PT_wizard
        before = dump(self.settings)
        log: list = []
        with self._view_override('UI'):
            if hasattr(cls, 'poll') and not cls.poll(bpy.context):
                return []
            panel = _PanelSelf(cls, FakeLayout(log))
            for name in ('draw_header', 'draw'):
                function = cls.__dict__.get(name)
                if function is not None:
                    function(panel, bpy.context)
        changed = _difference(before, dump(self.settings))
        self.assertEqual(changed, '', 'drawing must not write to Blender data')
        return collect(log)

    def run_modal(self, operator, events: Iterable = (), *, timeout: float = 120.0, **properties) -> set:
        """Call invoke() and then modal() of a real operator instance. Returns the last result.

        `operator` is an id ('retopro.generate') or an operator class; `properties` are passed to it. Each event is

        - an event type ('TIMER', 'ESC'), a pair ('A', 'RELEASE') or an object from `event()`;
        - a function, called with the operator between two events. As long as it returns False, a timer event is sent
          and it is called again: `lambda op: op.job_is_there` waits.

        When the events are used up and the operator still runs, it gets timer events until it ends. The text of its
        reports is in `self.reports`. Error reports do not raise here."""
        if isinstance(operator, type):
            operator = operator.bl_idname
        module, _, function = operator.partition('.')
        cls = getattr(bpy.types, f'{module.upper()}_OT_{function}')
        if not hasattr(cls, 'execute'):
            raise TypeError(f'{operator} has no execute(), so background Blender cannot start it')
        outcome: dict = {}

        def execute(op, context):              # background Blender turns INVOKE_DEFAULT into execute()
            try:
                outcome['result'] = self._drive(op, list(events), timeout)
            except BaseException as ex:        # noqa: BLE001 - raised again below
                outcome['error'] = ex
                return {'CANCELLED'}
            return outcome['result'] & {'FINISHED', 'CANCELLED'} or {'CANCELLED'}

        own = cls.__dict__.get('execute')
        cls.execute = execute
        self.reports = ''
        try:
            getattr(getattr(bpy.ops, module), function)(**properties)
        except RuntimeError as ex:             # poll failed, or an error report after the operator had run
            if not outcome:
                raise
            self.reports = str(ex)
        finally:
            if own is None:
                del cls.execute                # inherited from the job mixin
            else:
                cls.execute = own
        if 'error' in outcome:
            raise outcome['error']
        return outcome['result']

    def _drive(self, op, events: list, timeout: float) -> set:
        handlers: list = []
        timers: list = []
        manager = bpy.context.window_manager

        intervals: list = []                   # (seconds, window) of every timer the operator has asked for

        def timer_add(time_step, *args, **kwargs):
            intervals.append((time_step, kwargs.get('window')))
            timers.append(manager.event_timer_add(time_step, *args, **kwargs))
            return timers[-1]

        def timer_event():
            """A timer event, as Blender would send it: only an operator that has a timer of its own gets one. An
            operator that lost its timer would pass every test otherwise, and stand still in a real window."""
            self.assertTrue(timers, f'{op.bl_idname} waits for a timer event but has no timer: in a real window '
                                    'nothing would wake it up')
            seconds, window = intervals[-1]
            self.assertTrue(0.0 < seconds <= 1.0, f'{op.bl_idname}: a timer every {seconds} s cannot show progress')
            if bpy.context.window is not None:
                self.assertIsNotNone(window, f'{op.bl_idname}: the timer belongs to no window')
            return event('TIMER')

        def timer_remove(timer):
            manager.event_timer_remove(timer)
            timers.remove(timer)

        def handler_add(operator):
            handlers.append(operator)
            return True
        # Reads through to the current context, so that a test may switch the scene or the mode in between.
        fake_manager = _Proxy(manager, event_timer_add=timer_add, event_timer_remove=timer_remove,
                              modal_handler_add=handler_add)
        context = _Proxy(lambda: bpy.context, window_manager=fake_manager)
        limit = time.monotonic() + timeout

        def tick(item) -> set:
            if time.monotonic() > limit:
                self.fail(f'{op.bl_idname} was still running after {timeout:.0f} s')
            if item.type == 'TIMER':
                time.sleep(.01)
            return set(op.modal(context, item))
        try:
            result = set(op.invoke(context, event('LEFTMOUSE')))
            if 'RUNNING_MODAL' in result:
                self.assertEqual(len(handlers), 1, 'invoke() returned RUNNING_MODAL without a modal handler')
            events = list(events)
            while result & {'RUNNING_MODAL', 'PASS_THROUGH'} and not result & {'FINISHED', 'CANCELLED'}:
                item = events.pop(0) if events else 'TIMER'
                if callable(item):
                    if item(op) is not False:
                        continue
                    events.insert(0, item)
                    item = 'TIMER'
                if item == 'TIMER':
                    item = timer_event()
                elif isinstance(item, str):
                    item = event(item)
                elif isinstance(item, tuple):
                    item = event(*item)
                result = tick(item)
        except BaseException:
            if callable(getattr(type(op), 'cancel', None)):
                op.cancel(context)
            raise
        left = len(timers)
        for timer in list(timers):
            timer_remove(timer)
        self.assertEqual(left, 0, 'the operator ended without removing its timer')
        return result

    # -- engines --

    def _use_engine(self, command: list[str] | None, mode: str | None,
                    hard: list[str] | None = None) -> tuple[str, str]:
        """Set the commands of both engines (None: the installed one) and ask both. Returns the organic one's status."""
        self._engine_changed = True
        for name, value in ((ENGINES['organic'][1], json.dumps(command) if command else None),
                            (ENGINES['hard'][1], json.dumps(hard) if hard else None),
                            ('RETOPRO_FAKE_MODE', mode)):
            os.environ.pop(name, None)
            if value is not None:
                os.environ[name] = value
        return addon_module('core.engine_client').probe_engine(force=True)

    def use_fake_engine(self, mode: str = 'ok') -> None:
        """Let the addon start tests/fake_engine.py for both engines; the modes are listed there. The stand-in for the
        organic engine names its core, as the real one does; the one for the hard-surface engine says `hard`. Undone
        after the test."""
        fake = [python_executable(), FAKE_ENGINE, '--fake-core']
        self._use_engine([*fake, 'organic'], mode, [*fake, 'hard'])

    def use_real_engine(self, core: str = 'organic') -> None:
        """Let the addon start the real engines: `engine_binary()` and `engine_binary('hard')`. Skips the test when the
        one with this `core` is not there, and fails when it does not start."""
        path = engine_binary(core)
        if path is None:
            self.skipTest(f'no {core} engine is installed for this platform')
        # The installed ones are found by the addon itself, so that its lookup is tested as well.
        named = {name: [engine_binary(name)] if _named_engine(name) and engine_binary(name) else None
                 for name in ENGINES}
        self._use_engine(named['organic'], None, named['hard'])
        code, text = addon_module('core.engine_client').engine_status(core)
        self.assertEqual(code, 'OK', f'the engine {path} does not start: {text}')

    # -- nothing of the user's may change --

    @contextlib.contextmanager
    def assert_source_untouched(self, obj):
        """Mesh data, transform, parent, modifiers and materials of `obj` are the same afterwards. The object is found
        again by its name, so the block may save and reload the file."""
        name = obj.name
        before = self._object_state(obj)
        yield
        obj = bpy.data.objects.get(name)
        self.assertIsNotNone(obj, f'{name} is gone')
        changed = _difference(before, self._object_state(obj))
        self.assertEqual(changed, '', f'{name} was changed')

    @staticmethod
    def _object_state(obj) -> dict[str, str]:
        """Everything of an object that a step of the wizard could damage. Measured here, without the addon, except
        for `mesh_hash`: a guard that asks the addon cannot see what the addon overlooks. So the shape at the highest
        Multires level, the flags of the UV maps, visibility and display, collections, constraints, custom properties,
        and the nodes and image pixels of the materials are read by this file itself."""
        state = {'mesh': obj.data.name, 'mesh_hash': addon_module('core.mesh_bridge').mesh_hash(obj),
                 'parent': repr(obj.parent), 'full shape': _full_shape(obj)}
        if obj.type == 'MESH':
            state['uv maps'] = repr([(layer.name, layer.active, layer.active_render) for layer in obj.data.uv_layers])
        # Not the eye icon (`hide_get`): the wizard hides the source in the UV and Done steps, as its design says
        # (`core.scene.set_stage`), and shows it again in the others. That is a state of the view layer, not of the
        # object, and the tests of the steps check it.
        state['visibility'] = repr((obj.hide_render, obj.hide_viewport, obj.hide_select))
        state['display'] = repr((obj.display_type, obj.show_in_front, obj.show_wire, obj.show_all_edges))
        state['collections'] = repr(sorted(collection.name for collection in obj.users_collection))
        state['constraints'] = repr([(constraint.name, constraint.type) for constraint in obj.constraints])
        state['properties'] = repr({key: _plain_value(obj[key]) for key in obj.keys()})
        for name in ('matrix_world', 'matrix_basis', 'matrix_parent_inverse'):
            state[name] = repr([tuple(row) for row in getattr(obj, name)])
        state['modifiers'] = repr([(m.name, m.type) for m in obj.modifiers])
        for i, modifier in enumerate(obj.modifiers):
            state.update(dump(modifier, path=f'modifiers[{i}]', depth=2,
                              skip=lambda path, _: path.endswith(('.execution_time', '.is_active'))))
        state['materials'] = repr([(s.link, s.material and s.material.name) for s in obj.material_slots])
        for slot in obj.material_slots:
            tree = slot.material and slot.material.node_tree
            if tree:
                key = f'material {slot.material.name}'
                state[key + ' nodes'] = repr([(n.name, n.type) for n in tree.nodes])
                for node in tree.nodes:
                    # The node's own settings: its image, the stops of a colour ramp, the kind of an attribute.
                    state.update(dump(node, path=f'{key} {node.name}', depth=2, skip=_not_a_setting))
                    image = getattr(node, 'image', None)
                    if image is not None:
                        state[f'image {image.name}'] = _pixel_hash(image)
                state[key + ' links'] = repr(sorted((k.from_node.name, k.from_socket.identifier, k.to_node.name,
                                                     k.to_socket.identifier) for k in tree.links))
                for node in tree.nodes:
                    for socket in node.inputs:
                        value = getattr(socket, 'default_value', None)
                        state[f'{key} {node.name}.{socket.identifier}'] = repr(
                            list(value) if hasattr(value, '__len__') and not isinstance(value, str) else value)
        return state

    @contextlib.contextmanager
    def assert_preferences_untouched(self):
        """No preference has another value afterwards, `is_dirty` was not set, and no userpref.blend was written.
        The test repository and the addon's own entry do not count."""
        preferences = bpy.context.preferences
        own = (assets.PACKAGE, assets.PACKAGE.split('.')[1])

        def skip(path, value):
            return path == '.is_dirty' or (path in ('.addons', '.extensions.repos')
                                           and getattr(value, 'module', None) in own)
        config = bpy.utils.user_resource('CONFIG')

        def files():
            return {e.path: e.stat().st_mtime_ns for e in os.scandir(config) if e.name.startswith('userpref')} \
                if config and os.path.isdir(config) else {}
        dirty, written, before = preferences.is_dirty, files(), dump(preferences, skip=skip)
        preferences.is_dirty = False           # else a change could hide behind an older one
        try:
            yield
            preferences = bpy.context.preferences
            changed, now_dirty = _difference(before, dump(preferences, skip=skip)), preferences.is_dirty
        finally:
            bpy.context.preferences.is_dirty = dirty
        self.assertEqual(changed, '', 'preferences were changed')
        self.assertFalse(now_dirty, 'preferences were marked as changed')
        self.assertEqual(files(), written, 'userpref.blend was written')

    # -- scene content --

    def pick_source(self, obj) -> None:
        """Set `obj` as the wizard's source, like the object field does."""
        self.settings.source.object = obj

    def delete_like_user(self, obj) -> None:
        """Delete with X: the object leaves the scene, but pointers to it keep it alive (ARCHITECTURE 5.3)."""
        layer = bpy.context.view_layer
        self.assertEqual(bpy.context.mode, 'OBJECT', 'delete_like_user needs Object mode')
        others = [o for o in bpy.context.selected_objects if o != obj]
        active = layer.objects.active
        active = None if active == obj else active
        for other in others:
            other.select_set(False)
        obj.hide_set(False)
        obj.hide_viewport = obj.hide_select = False
        obj.select_set(True)
        layer.objects.active = obj
        self.assertEqual(bpy.ops.object.delete(), {'FINISHED'})
        for other in others:
            other.select_set(True)
        layer.objects.active = active

    def make_low(self, source, quads: int = 2000, uv: bool = True):
        """A finished retopo of `source` without an engine: a quad sphere shrunk onto it from outside, for shapes that
        are roughly star-shaped. It has role, source and link, scale 1, and the UV map `RetoProUV` by Smart UV Project.
        Makes `source` the wizard's source when none is set. The face count is 6 n^2 closest to `quads`."""
        from mathutils.bvhtree import BVHTree
        context = bpy.context
        bridge, scene = addon_module('core.mesh_bridge'), addon_module('core.scene')
        context.view_layer.update()
        if self.settings.source.object is None:
            self.pick_source(source)
        co, tris = bridge.world_triangles(context, source)
        tree = BVHTree.FromPolygons(co.tolist(), tris.tolist(), all_triangles=True)
        low, high = co.min(0).astype(float), co.max(0).astype(float)
        centre, half = (low + high) / 2, np.maximum((high - low) / 2, 1e-6)
        directions, faces = _quad_sphere(max(2, round((quads / 6) ** .5)))
        reach = 2 * float(np.linalg.norm(half))
        points = []
        for d in directions:
            aim = d * half
            aim /= np.linalg.norm(aim)
            hit = tree.ray_cast((centre + aim * reach).tolist(), (-aim).tolist())[0]
            points.append(hit if hit is not None else tree.find_nearest((centre + d * half).tolist())[0])
        matrix = bridge.rigid_matrix(source)
        me = bridge.build_mesh(source.name + '_retopo', np.array(points, np.float32), faces.ravel().astype(np.int32),
                               np.arange(0, faces.size + 1, 4, dtype=np.int32), matrix)
        me.shade_smooth()
        obj = bpy.data.objects.new(me.name, me)
        scene.link_beside(context, obj, source)
        obj.matrix_world = matrix
        obj.retopro.role, obj.retopro.source = 'LOW', source
        scene.set_link(context, source, low=obj)
        context.view_layer.update()
        if uv:
            self._smart_uv(obj)
        return obj

    @staticmethod
    def _smart_uv(obj) -> None:
        layer = bpy.context.view_layer
        selected, active = list(bpy.context.selected_objects), layer.objects.active
        uv = obj.data.uv_layers.new(name='RetoProUV')
        obj.data.uv_layers.active = uv
        uv.active_render = True
        for other in selected:
            other.select_set(False)
        obj.select_set(True)
        layer.objects.active = obj
        bpy.ops.object.mode_set(mode='EDIT')
        bpy.ops.mesh.select_all(action='SELECT')
        bpy.ops.uv.smart_project(island_margin=.005)
        bpy.ops.object.mode_set(mode='OBJECT')
        obj.select_set(False)
        for other in selected:
            other.select_set(True)
        layer.objects.active = active
        obj.retopro.uv_layer, obj.retopro.uv_origin = 'RetoProUV', 'AUTO'

    def make_bake(self, low, maps: Iterable[str] = ('NORMAL',)) -> dict:
        """What a finished bake leaves behind, without baking: 16 x 16 images in `self.tmp('maps')`, loaded into the
        file, `<low>_bake.json` beside them, and a valid manifest in `low.retopro.bake_json`, which is returned."""
        bridge, source_api = addon_module('core.mesh_bridge'), addon_module('source.api')
        folder, size = self.tmp('maps'), 16
        os.makedirs(folder, exist_ok=True)
        stem = ''.join(c if c.isascii() and (c.isalnum() or c in '._-') else '_' for c in low.name)
        uv_layer = low.retopro.uv_layer or (low.data.uv_layers.active.name if low.data.uv_layers else '')
        diagonal = float(np.linalg.norm(low.dimensions))
        cage = {'mode': 'AUTO', 'extrusion': .02 * diagonal, 'ray_distance': .04 * diagonal,
                'max_outward': .01 * diagonal, 'max_inward': .01 * diagonal, 'diagonal': diagonal}
        entries = {}
        for kind in maps:
            suffix, form = {'NORMAL': ('normal.png', 'PNG16'), 'HEIGHT': ('height.exr', 'EXR32'),
                            'AO': ('ao.png', 'PNG8'), 'COLOR': ('color.png', 'PNG8')}[kind]
            path = os.path.join(folder, f'{stem}_{suffix}')
            pixels = _pixels(kind, size, .01 * diagonal)
            _write_image(path, pixels, form)
            image = bpy.data.images.load(path, check_existing=True)
            image.name = os.path.splitext(os.path.basename(path))[0]
            image.colorspace_settings.name = 'sRGB' if kind == 'COLOR' else 'Non-Color'
            entry = {'type': kind, 'file': path, 'format': form, 'width': size, 'height': size,
                     'colorspace': image.colorspace_settings.name, 'seconds': .1, 'ok': True, 'image': image.name,
                     'resolution': size, 'cage': cage}
            if kind == 'NORMAL':
                entry['convention'] = 'OPENGL'
            if kind == 'HEIGHT':
                entry.update(midlevel=0.0, scale=1.0, min=float(pixels.min()), max=float(pixels.max()))
            entries[kind] = entry
        manifest = {'schema': 1,
                    'low_key': bridge.fingerprint(bpy.context, low, evaluated=False, uv_layer=uv_layer),
                    'source_key': source_api.source_key(bpy.context, refresh=True), 'uv_layer': uv_layer,
                    'maps': entries, 'failed': [], 'warnings': []}
        text = json.dumps(manifest)
        with open(os.path.join(folder, stem + '_bake.json'), 'w', encoding='utf-8') as fh:
            fh.write(text)
        low.retopro.bake_json = text
        return manifest


# -- small builders --------------------------------------------------------------------------------------------------

def _quad_sphere(n: int) -> tuple[np.ndarray, np.ndarray]:
    """Unit directions and quads (counter-clockwise from outside) of a cube with n x n quads per side."""
    a, b = (x.ravel() for x in np.meshgrid(np.arange(n + 1), np.arange(n + 1), indexing='ij'))
    i, j = (x.ravel() for x in np.meshgrid(np.arange(n), np.arange(n), indexing='ij'))
    points, faces = [], []
    for axis in range(3):
        for side in (0, n):
            p = np.empty((a.size, 3), np.int64)
            p[:, axis], p[:, (axis + 1) % 3], p[:, (axis + 2) % 3] = side, a, b
            q = i * (n + 1) + j + len(points) * a.size
            quad = np.stack([q, q + n + 1, q + n + 2, q + 1], 1)
            points.append(p)
            faces.append(quad if side else quad[:, ::-1])
    p = np.concatenate(points)
    _, first, index = np.unique(p @ np.array([(n + 1) ** 2, n + 1, 1]), return_index=True, return_inverse=True)
    v = np.tan((p[first] * 2 / n - 1) * np.pi / 4)      # even angles instead of even lengths
    return v / np.linalg.norm(v, axis=1, keepdims=True), index.ravel()[np.concatenate(faces)]


def _pixels(kind: str, size: int, height: float) -> np.ndarray:
    """A plausible image that is not constant: (size, size, 3) or (size, size, 1), float32."""
    y, x = np.meshgrid(np.linspace(-1, 1, size), np.linspace(-1, 1, size), indexing='ij')
    if kind == 'NORMAL':
        n = np.stack([.3 * x, .3 * y, np.ones_like(x)], 2)
        out = n / np.linalg.norm(n, axis=2, keepdims=True) * .5 + .5
    elif kind == 'HEIGHT':
        out = (height * np.sin(3 * x) * np.cos(2 * y))[..., None]
    elif kind == 'AO':
        out = (.7 + .3 * x * y)[..., None]
    else:
        out = np.stack([.5 + .4 * x, .5 + .4 * y, np.full_like(x, .3)], 2)
    return out.astype(np.float32)


def _write_image(path: str, pixels: np.ndarray, form: str) -> None:
    import OpenImageIO as oiio
    out = oiio.ImageOutput.create(path)
    depth = {'PNG8': 'uint8', 'PNG16': 'uint16', 'EXR32': 'float'}[form]
    spec = oiio.ImageSpec(pixels.shape[1], pixels.shape[0], pixels.shape[2], depth)
    if out is None or not out.open(path, spec) or not out.write_image(pixels) or not out.close():
        raise OSError(f'cannot write {path}: {oiio.geterror()}')
