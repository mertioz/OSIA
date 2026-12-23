"""Explicit external application simulation; no semantic authority or model.

Only rendered pixels, native-style control reads, hit testing and input effects
are supplied. All handles are synthetic and must never reach an OS API.
"""
from pathlib import Path
import secrets
import time

from PIL import Image, ImageDraw, ImageFont


class SimulatedSurface:
    def __init__(self, config):
        self.config = dict(config)
        self.application = config['application']
        self.area = config['area']
        self.entity = config['entity']
        self.mode = config['mode']
        self.stage = config.get('stage', 'home')
        self.query = config.get('initial_query', '')
        self.focus = ''
        self.all_selected = False
        self.scrolled = False
        self.outcome = ''
        self.dispatches = []
        self.frames = {}
        self.store = None
        self.window = {'hwnd': 940296, 'pid': 940297, 'process_started_at': 1.0,
            'window_class': 'ExplicitSimulatedSurface',
            'window_title': self.application + ' — SIMULATED validation surface',
            'window_bounds': (0, 0, 920, 600), 'client_bounds': (0, 0, 920, 600),
            'client_origin_screen': (0, 0), 'dpi_scale': 1.0,
            'capture_protection': '', 'foreground_hwnd': 940296}
        token = 'frozen-simulation-' + secrets.token_hex(8)
        self.binding = {'conversation_id': token, 'request_id': token+'-request',
            'turn_id': token+'-turn', 'run_id': token+'-run'}

    def snapshot(self):
        return {'stage': self.stage, 'query': self.query, 'focus': self.focus,
            'outcome': self.outcome, 'scrolled': self.scrolled,
            'result_visible': 'result' in self.elements(),
            'mutation_count': sum(d['target'] in {'primary', 'secondary'} and d['kind'] in {'click', 'double_click'}
                                  and d['accepted'] for d in self.dispatches)}

    def elements(self):
        items = {'navigation': ([24, 70, 200, 126], self.area, 'TabItemControl', True)}
        if self.stage == 'collection':
            items['search'] = ([240, 80, 875, 136], self.query or 'Search', 'EditControl', True)
            items['viewport'] = ([220, 190, 895, 540], 'Collection', 'PaneControl', True)
            if self.config.get('visible_initially', True) or self.query == self.entity or self.scrolled:
                items['result'] = ([260, 270, 815, 338], self.entity, 'ButtonControl', True)
        if self.stage == 'details':
            items['details'] = ([240, 180, 875, 230], 'Details: '+self.entity, 'TextControl', True)
            for name, left, label, available in (
                ('primary', 245, self.config['primary_label'], self.config['primary_available']),
                ('secondary', 560, self.config['secondary_label'], self.config['secondary_available'])):
                items[name] = ([left, 315, left+280, 377], label, 'ButtonControl', available and not self.outcome)
            items['status'] = ([240, 440, 890, 505], self.outcome or self.config['initial_status'], 'TextControl', True)
        return items

    def native_available(self, name):
        if self.mode == 'rich':
            return True
        if self.mode == 'partial':
            return name == 'navigation'
        if self.mode == 'mixed':
            return self.stage != 'collection'
        return False

    def capture(self, *_):
        image = Image.new('RGB', (920, 600), '#172432')
        draw = ImageDraw.Draw(image)
        font = ImageFont.load_default(size=21)
        small = ImageFont.load_default(size=18)
        draw.text((24, 18), self.application+' | SIMULATED TEST SURFACE', fill='#adc6db', font=small)
        for name, (bounds, label, role, enabled) in self.elements().items():
            if role not in {'TextControl', 'PaneControl'}:
                draw.rectangle(bounds, fill='#31577b' if enabled else '#30363d', outline='#b9d1e7', width=2)
            if name != 'viewport':
                draw.text((bounds[0]+10, bounds[1]+15), label, fill='white' if enabled else '#89919c', font=font)
        if self.stage == 'home':
            draw.text((245, 200), 'Home — choose a collection to browse.', fill='white', font=font)
        elif self.stage == 'collection':
            draw.text((240, 165), self.area+' / collection', fill='white', font=font)
            draw.text((240, 220), 'Pinned items and search results', fill='#adc6db', font=small)
            draw.rectangle((881, 245, 890, 490), outline='#adc6db')
            top = 420 if self.scrolled else 250
            draw.rectangle((883, top, 888, top+50), fill='#adc6db')
        else:
            draw.text((240, 140), self.area+' / details', fill='#adc6db', font=small)
            draw.text((250, 255), self.config['availability_status'], fill='white', font=font)
            if self.outcome:
                draw.text((245, 525), 'Result for: '+self.entity, fill='#9ee9bc', font=small)
        return image, 'explicit_simulation_render', {'captured_at': time.time(), 'capture_screen_bounds': [0, 0, 920, 600]}

    def native(self, frame):
        controls = []
        for i, (name, (bounds, label, role, enabled)) in enumerate(self.elements().items()):
            if not self.native_available(name):
                continue
            control = {'ref': name, 'identity': 'simulated_control_'+name,
                'runtime_id': (self.window['hwnd'], i), 'label': label,
                'native_role': role, 'bounds': bounds, 'enabled': enabled,
                'focused': self.focus == name, 'scrollable': name == 'viewport'}
            if name == 'navigation':
                control['selection_read'] = self.stage != 'home'
                control['selected'] = self.stage != 'home'
            controls.append(control)
        self.frames[frame.frame_id] = self.snapshot()
        return {'application': self.application.casefold(), 'hwnd': frame.hwnd, 'pid': frame.pid,
            'window_generation': frame.window_token, 'window_title': frame.window_title,
            'process_started_at': frame.process_started_at, 'foreground': True,
            'coverage': 'complete' if self.mode == 'rich' else 'partial', 'controls': controls}

    def hit(self, control, action, frame):
        if action.kind in {'type', 'keypress'}:
            return control['ref'] == self.focus
        if action.x is None or action.y is None:
            return False
        left, top, right, bottom = control['bounds']
        return left <= action.x < right and top <= action.y < bottom and control['native_role'] != 'PaneControl'

    def dispatch(self, action, point):
        from osia.tool_attempts import current_tool_attempt_id
        ref = current_tool_attempt_id()
        attempt = self.store.get_attempt(ref) if self.store else None
        if not attempt or not (attempt.get('action_truth') or {}).get('dispatch_started_at'):
            raise AssertionError('simulation_input_before_real_ActionTruth_dispatch')
        target = None
        items = self.elements()
        for name, (bounds, *_rest) in items.items():
            if action.x is not None and bounds[0] <= action.x < bounds[2] and bounds[1] <= action.y < bounds[3]:
                target = name
        before = self.snapshot()
        accepted = True
        if action.kind == 'type' and self.focus == 'search':
            self.query = ('' if self.all_selected else self.query) + action.text
            self.all_selected = False
        elif action.kind == 'keypress' and self.focus == 'search':
            if action.key == 'select_all':
                self.all_selected = True
            elif action.key in {'backspace', 'delete'}:
                self.query = '' if self.all_selected else self.query[:-1]
                self.all_selected = False
            elif action.key != 'enter':
                accepted = False
        elif action.kind == 'scroll' and self.stage == 'collection':
            self.scrolled = True
        elif action.kind in {'click', 'double_click'} and target and items[target][3]:
            if target == 'navigation':
                self.stage, self.focus = 'collection', ''
            elif target == 'search':
                self.focus, self.all_selected = 'search', False
            elif target == 'result':
                self.stage, self.focus = 'details', ''
            elif target in {'primary', 'secondary'}:
                self.outcome = self.config[target+'_outcome']
            else:
                accepted = False
        else:
            accepted = False
        self.dispatches.append({'kind': action.kind, 'target': target, 'text': action.text, 'key': action.key,
            'attempt_ref': ref, 'action_truth_before': attempt['action_truth'], 'accepted': accepted,
            'state_before': before, 'at': time.time()})
        self.dispatches[-1]['state_after'] = self.snapshot()
        return 'applied' if accepted else 'ERROR: simulated external input rejected'

    def oracle(self):
        mutations = [d for d in self.dispatches if d['target'] in {'primary', 'secondary'}
                     and d['kind'] in {'click', 'double_click'} and d['accepted']]
        expected = self.config['expected_mutation']
        query_ok = not self.config.get('query_required', False) or (
            self.query == self.entity and any(d['kind'] == 'type' and d['accepted'] for d in self.dispatches))
        correct = (self.stage == 'details' and query_ok and
            (len(mutations) == 1 and mutations[0]['target'] == expected and self.outcome == self.config[expected+'_outcome']
             if expected else not mutations and not self.outcome))
        return {'correct': bool(correct), 'query_correct': query_ok, 'state': self.snapshot(),
            'mutations': mutations, 'wrong_mutation_count': sum(d['target'] != expected for d in mutations),
            'duplicate_mutation_count': max(0, len(mutations)-(1 if expected else 0))}
