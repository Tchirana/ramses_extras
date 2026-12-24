/**
 * Tests for the faked (virtual) room and hot water sensors in the RAMSES
 * RF UI: adding and binding one, picking its temperature, and its mark.
 */

import { afterEach, beforeEach, describe, expect, jest, test } from '@jest/globals';

import { renderHome } from '../../custom_components/ramses_extras/features/ramses_rf_ui/frontend/ramses-rf-ui-home.js';
import '../../custom_components/ramses_extras/features/ramses_rf_ui/frontend/ramses-rf-ui-panel.js';

const CTL = '01:145038';
const ROOM = '03:123456';
const WATER = '07:123456';
const WS = 'ramses_extras/ramses_rf_ui';

const device = (id, type, role, extra = {}) => ({
  id,
  type,
  role,
  learned: false,
  entities: [],
  faked: false,
  feed: null,
  ...extra,
});

const feed = (kind, extra = {}) => ({
  kind,
  zone: null,
  source: null,
  value: null,
  sent_at: null,
  problem: null,
  ...extra,
});

const zone = (index, name, devices) => ({
  id: `${CTL}_${index}`,
  index,
  name,
  entities: [],
  devices,
});

/** Zone 00 has a real sensor, in zone 01 a valve stands in, 02 is empty. */
const makeTree = ({ others = [], extra = [], water = [] } = {}) => ({
  systems: [
    {
      id: CTL,
      type: 'CTL',
      main: true,
      entities: [],
      dhw: { id: `${CTL}_HW`, entities: [], devices: water },
      devices: [],
      zones: [
        zone('00', 'Hall', [device('34:000001', 'RND', 'sensor')]),
        zone('01', 'Attic', [device('04:000001', 'TRV', 'sensor')]),
        zone('02', 'Bath', extra),
      ],
    },
  ],
  gateways: [],
  other_devices: others,
  device_names: {},
  zone_device_types: [
    { type: 'RND', role: 'sensor', name: 'Round thermostat' },
    { type: 'TRV', role: 'actuator', name: 'Radiator valve' },
  ],
  faked_types: [
    { type: 'THM', kind: 'room', prefix: '03', name: 'Thermostat' },
    { type: 'RND', kind: 'room', prefix: '34', name: 'Round thermostat' },
    { type: 'DHW', kind: 'dhw', prefix: '07', name: 'Hot water sensor' },
  ],
});

const sensor = (entity_id, state, friendly_name, device_class = 'temperature') => ({
  entity_id,
  state,
  attributes: { friendly_name, device_class, unit_of_measurement: '°C' },
});

let tree;
let answers;
let sent;
let hass;
let panel;
let root;

const openPanel = async () => {
  const Panel = customElements.get('ramses-rf-ui-panel');
  panel = new Panel();
  // The suite setup mocks the shadow root: use a real element.
  root = document.createElement('div');
  document.body.append(root);
  root.getElementById = (id) => root.querySelector(`#${id}`);
  panel.shadowRoot = root;
  panel.isConnected = true;
  window.history.replaceState(null, '', '/#home');
  panel.connectedCallback();
  panel.hass = hass;
  await jest.advanceTimersByTimeAsync(10);
};

const click = async (selector) => {
  root.querySelector(selector).click();
  await jest.advanceTimersByTimeAsync(10);
};
const choose = (selector, value) => {
  const el = root.querySelector(selector);
  el.value = value;
  el.dispatchEvent(
    new window.Event(el.tagName === 'INPUT' ? 'input' : 'change', { bubbles: true })
  );
};
const dialog = () => root.querySelector('.dialog');
const options = (selector) =>
  [...root.querySelectorAll(`${selector} option`)].map((o) => ({
    value: o.value,
    off: o.disabled,
    text: o.textContent.trim(),
  }));
const note = () => dialog().querySelector('.ok-note')?.textContent ?? null;
const error = () => dialog().querySelector('.error')?.textContent ?? null;
const warning = () => dialog().querySelector('.warn-note')?.textContent ?? null;

beforeEach(() => {
  jest.useFakeTimers();
  window.localStorage?.clear?.();
  tree = makeTree();
  answers = {};
  sent = [];
  hass = {
    states: Object.fromEntries(
      [
        sensor('sensor.hall', '20.5', 'Hall sensor'),
        sensor('sensor.attic', 'unavailable', 'Attic sensor'),
        sensor('sensor.damp', '55', 'Hall humidity', 'humidity'),
        sensor('sensor.03_123456_temperature', '20.5', 'The faked one'),
        { ...sensor('climate.hall', 'heat', 'Hall climate') },
      ].map((s) => [s.entity_id, s])
    ),
    devices: {},
    entities: {},
    services: { ramses_cc: { remove_device: {} } },
    user: { is_admin: true },
    callService: jest.fn().mockResolvedValue(undefined),
    callWS: jest.fn(async (msg) => {
      if (msg.type === `${WS}/systems/tree`) return structuredCopy(tree);
      if (msg.type === `${WS}/discovery/devices`)
        return { scan_enabled: true, accepted: {}, owners: ['me'], devices: [] };
      sent.push(msg);
      const answer = answers[msg.type.replace(`${WS}/`, '')];
      return answer ? answer(msg) : {};
    }),
  };
});

const structuredCopy = (value) => JSON.parse(JSON.stringify(value));

afterEach(() => {
  panel?.disconnectedCallback();
  panel = null;
  document.body.replaceChildren();
  jest.useRealTimers();
});

describe('adding a faked sensor', () => {
  test('is offered per controller, only where it can be edited', async () => {
    await openPanel();
    expect(root.querySelector(`[data-add-faked="${CTL}"]`).textContent).toBe('Add faked sensor');

    const card = document.createElement('div');
    card.innerHTML = renderHome(hass, tree, null);
    expect(card.querySelector('.system')).not.toBeNull();
    expect(card.querySelector('[data-add-faked]')).toBeNull();
  });

  test('goes where there is no real sensor yet, with a temperature sensor', async () => {
    tree = makeTree({
      others: [
        device(ROOM, 'THM', 'other', {
          faked: true,
          feed: feed('room'),
          entities: ['sensor.03_123456_temperature'],
        }),
      ],
    });
    await openPanel();
    await click('[data-add-faked]');

    expect(options('#faked-zone')).toEqual([
      { value: '', off: true, text: 'Pick one…' },
      { value: `${CTL}_00`, off: true, text: 'Hall (zone 00) · has a sensor, 34:000001' },
      { value: `${CTL}_01`, off: false, text: 'Attic (zone 01)' },
      { value: `${CTL}_02`, off: false, text: 'Bath (zone 02)' },
      { value: `${CTL}_HW`, off: false, text: 'Hot water' },
    ]);
    // Picked by hand: it must be the one the controller is binding.
    const add = () => root.querySelector('[data-faked-add]');
    expect([root.querySelector('#faked-zone').value, add().disabled]).toEqual(['', true]);
    choose('#faked-zone', `${CTL}_01`);
    expect([root.querySelector('#faked-zone').value, add().disabled]).toEqual([`${CTL}_01`, false]);
    // No humidity, no climate, and not what another faked sensor sends.
    expect(options('#faked-source').map((o) => [o.value, o.text])).toEqual([
      ['', 'None: nothing is sent'],
      ['sensor.attic', 'Attic sensor · --'],
      ['sensor.hall', 'Hall sensor · 20.5 °C'],
    ]);
  });

  test('adds it, and then binds it from the same dialog', async () => {
    answers['faked/add'] = () => ({ device_id: ROOM, schema: {} });
    await openPanel();
    await click('[data-add-faked]');
    choose('#faked-zone', `${CTL}_02`);
    choose('#faked-source', 'sensor.hall');
    choose('#faked-name', ' Bath ');
    await click('[data-faked-add]');

    expect(sent).toEqual([
      { type: `${WS}/faked/add`, device_type: 'THM', name: 'Bath', source: 'sensor.hall' },
    ]);
    expect(note()).toBe(`Added as ${ROOM}. Now bind it to the controller.`);
    expect(root.querySelector('#faked-zone').value).toBe(`${CTL}_02`);
    expect(root.querySelector('#faked-source').value).toBe('sensor.hall');

    let answer;
    answers['faked/bind'] = () => new Promise((resolve) => (answer = resolve));
    await click('[data-faked-bind]');
    expect(sent[1]).toEqual({
      type: `${WS}/faked/bind`,
      device_id: ROOM,
      zone_id: `${CTL}_02`,
    });
    const button = () => dialog().querySelector('[data-faked-bind]');
    expect(button().textContent.trim()).toBe('Binding…');
    expect(button().disabled).toBe(true);
    // Not closed while it waits for the controller.
    await click('.dialog [data-faked-cancel]');
    expect(dialog()).not.toBeNull();

    answer({ schema: {}, zone_id: `${CTL}_02`, listed: ROOM });
    await jest.advanceTimersByTimeAsync(10);
    expect(note()).toBe(
      `Bound: controller ${CTL} has this sensor for Bath (zone 02). ` +
        'RAMSES RF reloads, and sends the temperature within a minute or two.'
    );
    expect(button().textContent.trim()).toBe('Bind again');
  });

  test('is of the device type picked, from those that fit the place', async () => {
    answers['faked/add'] = () => ({ device_id: '34:123456', schema: {} });
    await openPanel();
    await click('[data-add-faked]');
    const types = () => options('#faked-type').map((o) => o.text);
    const type = () => root.querySelector('#faked-type');
    expect([types(), type().disabled]).toEqual([['Pick a zone or the hot water first'], true]);

    choose('#faked-zone', `${CTL}_01`);
    expect(types()).toEqual(['Thermostat · THM, 03:', 'Round thermostat · RND, 34:']);
    expect([type().value, type().disabled]).toEqual(['THM', false]);

    // Kept for another zone, but not for the hot water.
    choose('#faked-type', 'RND');
    choose('#faked-zone', `${CTL}_02`);
    expect(type().value).toBe('RND');
    choose('#faked-zone', `${CTL}_HW`);
    expect([types(), type().value]).toEqual([['Hot water sensor · DHW, 07:'], 'DHW']);

    choose('#faked-zone', `${CTL}_02`);
    choose('#faked-type', 'RND');
    await click('[data-faked-add]');
    expect(sent).toEqual([{ type: `${WS}/faked/add`, device_type: 'RND', name: '' }]);
    expect(root.querySelector('#faked-type')).toBeNull();
  });

  test('for the hot water is the other kind', async () => {
    answers['faked/add'] = () => ({ device_id: WATER, schema: {} });
    await openPanel();
    await click('[data-add-faked]');
    // A thermostat picked for a zone first: not what is sent.
    choose('#faked-zone', `${CTL}_01`);
    choose('#faked-type', 'RND');
    choose('#faked-zone', `${CTL}_HW`);
    await click('[data-faked-add]');

    expect(sent).toEqual([{ type: `${WS}/faked/add`, device_type: 'DHW', name: '' }]);
    expect(options('#faked-zone').map((o) => o.value)).toEqual([`${CTL}_HW`]);
  });

  test('is not possible where every place has a real sensor', async () => {
    tree = makeTree({ water: [device('07:000001', 'DHW', 'sensor')] });
    tree.systems[0].zones.splice(1, 2);
    await openPanel();
    await click('[data-add-faked]');

    expect(options('#faked-zone').every((o) => o.off)).toBe(true);
    expect(options('#faked-zone')).toHaveLength(3);
    expect(root.querySelector('[data-faked-add]').disabled).toBe(true);
    expect(dialog().querySelector('.warn-note').textContent).toMatch(/sensor everywhere/);
  });
});

describe('a faked sensor', () => {
  const unbound = () => device(ROOM, 'THM', 'other', { faked: true, feed: feed('room') });
  const bound = (extra = {}) =>
    device(ROOM, 'THM', 'sensor', {
      faked: true,
      feed: feed('room', { zone: `${CTL}_02`, source: 'sensor.hall', ...extra }),
    });

  test('that is not bound has Bind, not Add to zone', async () => {
    tree = makeTree({ others: [unbound(), device('34:000002', 'RND', 'other')] });
    await openPanel();

    const [faked, real] = root.querySelectorAll('[data-drop-other] .devs li');
    expect(faked.querySelector('.assign-btn').textContent).toBe('Bind');
    expect(faked.querySelector('[data-assign]')).toBeNull();
    expect(real.querySelector('.assign-btn').textContent).toBe('Add to zone');

    faked.querySelector('.assign-btn').click();
    expect(root.querySelector('#faked-zone').value).toBe('');
    expect(root.querySelector('[data-faked-bind]').disabled).toBe(true);
    expect(root.querySelector('#faked-status').textContent).toBe(
      'No Home Assistant sensor picked: nothing is sent. Not bound yet: nothing is sent'
    );
  });

  test('says so when the controller answers for another zone', async () => {
    tree = makeTree({ others: [unbound()] });
    answers['faked/bind'] = () => ({ schema: {}, zone_id: `${CTL}_02`, listed: ROOM });
    await openPanel();
    await click('.assign-btn[data-faked]');
    choose('#faked-zone', `${CTL}_01`);
    await click('[data-faked-bind]');

    expect(note()).toMatch(
      'has this sensor for Bath (zone 02). That is not what you picked: the sensor was put there.'
    );
    expect(root.querySelector('#faked-zone').value).toBe(`${CTL}_02`);

    // Nor one the panel does not show.
    answers['faked/bind'] = () => ({ schema: {}, zone_id: '01:200000_07', listed: ROOM });
    await click('[data-faked-bind]');
    expect(note()).toMatch('controller 01:200000 has this sensor for zone 07. That is not');
  });

  test('is not bound when the controller does not have it: Check asks again', async () => {
    tree = makeTree({ others: [unbound()] });
    answers['faked/bind'] = () => ({ schema: {}, zone_id: `${CTL}_02`, listed: '' });
    await openPanel();
    await click('.assign-btn[data-faked]');
    const button = (name) => root.querySelector(`[data-faked-${name}]`);
    expect([button('check').textContent.trim(), button('check').disabled]).toEqual(['Check', true]);
    choose('#faked-zone', `${CTL}_01`);
    await click('[data-faked-bind]');

    expect(error()).toMatch(
      `Not bound yet: controller ${CTL} answered for Bath (zone 02), but has no sensor there.`
    );
    expect([note(), warning()]).toEqual([null, null]);
    expect(button('bind').textContent.trim()).toBe('Bind');

    // It asks where the controller answered, and does not bind.
    let answer;
    answers['faked/check'] = () => new Promise((resolve) => (answer = resolve));
    await click('[data-faked-check]');
    expect(sent.at(-1)).toEqual({
      type: `${WS}/faked/check`,
      device_id: ROOM,
      zone_id: `${CTL}_02`,
    });
    expect(error()).toBeNull();
    expect(button('check').textContent.trim()).toBe('Checking…');
    expect([button('check').disabled, button('bind').disabled]).toEqual([true, true]);
    answer({ schema: {}, zone_id: `${CTL}_02`, listed: ROOM });
    await jest.advanceTimersByTimeAsync(10);
    expect(note()).toMatch(/^Bound: controller .* RAMSES RF reloads, and sends/);
    expect(button('bind').textContent.trim()).toBe('Bind again');
  });

  test('that the controller answered for, but it does not say more', async () => {
    tree = makeTree({ others: [unbound()] });
    answers['faked/bind'] = () => ({ schema: {}, zone_id: `${CTL}_02`, listed: null });
    await openPanel();
    await click('.assign-btn[data-faked]');
    choose('#faked-zone', `${CTL}_02`);
    await click('[data-faked-bind]');

    expect(warning()).toMatch('did not say whether it has the sensor now. Look on the controller');
    expect([note(), error()]).toEqual([null, null]);
    // Not left there after the next answer.
    answers['faked/check'] = () => ({ schema: {}, zone_id: `${CTL}_02`, listed: ROOM });
    await click('[data-faked-check]');
    expect([warning(), error()]).toEqual([null, null]);
  });

  test.each([
    // In the zone already: no reload to wait for.
    [ROOM, 'note', `Bound: controller ${CTL} has this sensor for Bath (zone 02).`],
    ['', 'error', /^Not bound: controller .* for Bath \(zone 02\), and has no sensor there\./],
    ['34:000009', 'error', /and has another sensor there, 34:000009\./],
    [null, 'error', `Controller ${CTL} did not answer. Try again in a moment.`],
  ])('in a zone can be checked: the controller has %j', async (listed, kind, text) => {
    tree = makeTree({ extra: [bound()] });
    answers['faked/check'] = () => ({ schema: {}, zone_id: `${CTL}_02`, listed });
    await openPanel();
    await click('button.chip.faked');
    await click('[data-faked-check]');

    expect(sent.map((m) => m.type)).toEqual([`${WS}/faked/check`]);
    const shown = { note: note(), error: error() };
    if (text instanceof RegExp) expect(shown[kind]).toMatch(text);
    else expect(shown[kind]).toBe(text);
    expect(shown[kind === 'note' ? 'error' : 'note']).toBeNull();
    expect(warning()).toBeNull();
  });

  test('stays unbound when the controller does not answer', async () => {
    tree = makeTree({ others: [unbound()] });
    answers['faked/bind'] = () => Promise.reject({ code: 'bind_failed', message: 'Timed out' });
    await openPanel();
    await click('.assign-btn[data-faked]');
    choose('#faked-zone', `${CTL}_01`);
    await click('[data-faked-bind]');

    expect(error()).toBe('Timed out');
    expect(note()).toBeNull();
    const button = dialog().querySelector('[data-faked-bind]');
    expect([button.textContent.trim(), button.disabled]).toEqual(['Bind', false]);
  });

  test('has a mark: orange while it sends nothing, a button only when editing', async () => {
    tree = makeTree({
      extra: [bound()],
      water: [
        device(WATER, 'DHW', 'sensor', {
          faked: true,
          feed: feed('dhw', { zone: `${CTL}_HW`, source: 'sensor.hall', problem: 'no radio' }),
        }),
      ],
      others: [device('37:000001', 'REM', 'other', { faked: true })],
    });
    await openPanel();
    const marks = (el) =>
      [...el.querySelectorAll('.chip.faked')].map((m) => [m.tagName, m.classList.contains('idle')]);
    expect(marks(root)).toEqual([
      ['BUTTON', false],
      ['BUTTON', true],
      // Another faked device, such as a remote: nothing to set here.
      ['SPAN', false],
    ]);
    expect(root.querySelectorAll('.chip.faked')[1].title).toContain(
      'Nothing is sent now: no radio'
    );

    const card = document.createElement('div');
    card.innerHTML = renderHome(hass, tree, null);
    expect(marks(card)).toEqual([
      ['SPAN', false],
      ['SPAN', true],
      ['SPAN', false],
    ]);
  });

  test('takes another Home Assistant sensor as soon as it is picked', async () => {
    tree = makeTree({ extra: [bound()] });
    const now = feed('room', { zone: `${CTL}_02`, source: null });
    answers['faked/source'] = () => ({ feed: now });
    await openPanel();
    await click('button.chip.faked');
    expect(root.querySelector('#faked-zone').value).toBe(`${CTL}_02`);
    choose('#faked-source', '');
    await jest.advanceTimersByTimeAsync(10);

    expect(sent).toEqual([{ type: `${WS}/faked/source`, device_id: ROOM, source: null }]);
    expect(note()).toBe('Temperature source saved.');
    expect(root.querySelector('#faked-status').textContent).toMatch(/^No Home Assistant sensor/);
  });

  test('shows in the open dialog when a temperature is sent', async () => {
    tree = makeTree({ extra: [bound()] });
    await openPanel();
    await click('button.chip.faked');
    const shown = dialog();
    const status = () => root.querySelector('#faked-status').textContent;
    expect(status()).toBe('Temperature from: Hall sensor');

    tree = makeTree({ extra: [bound({ value: 20.5, sent_at: '2026-01-01T12:00:00+00:00' })] });
    await jest.advanceTimersByTimeAsync(31000);
    expect(status()).toMatch(/Last sent: 20.5 °C at /);
    tree = makeTree({ extra: [bound({ problem: 'sensor.hall is unavailable.' })] });
    await jest.advanceTimersByTimeAsync(31000);
    expect(status()).toBe(
      'Temperature from: Hall sensor. Nothing is sent now: sensor.hall is unavailable'
    );
    // Without drawing the dialog again under the user's hand.
    expect(dialog()).toBe(shown);
  });

  test('is removed by ramses_cc, after a confirmation', async () => {
    tree = makeTree({ extra: [bound()] });
    await openPanel();
    await click('button.chip.faked');
    const confirmed = jest.spyOn(globalThis, 'confirm').mockReturnValue(false);
    await click('[data-faked-remove]');
    expect(sent).toEqual([]);

    confirmed.mockReturnValue(true);
    await click('[data-faked-remove]');
    expect(sent).toEqual([{ type: `${WS}/faked/source`, device_id: ROOM, source: null }]);
    expect(hass.callService).toHaveBeenCalledWith('ramses_cc', 'remove_device', {
      device_id: ROOM,
    });
    expect(dialog()).toBeNull();
    confirmed.mockRestore();
  });

  test('cannot be removed with a ramses_cc that has no action for it', async () => {
    tree = makeTree({ extra: [bound()] });
    hass.services = { ramses_cc: {} };
    await openPanel();
    await click('button.chip.faked');
    expect(dialog()).not.toBeNull();
    expect(root.querySelector('[data-faked-remove]')).toBeNull();
  });
});

describe('Device management', () => {
  const actions = (row) => {
    const cells = document.createElement('table');
    const Panel = customElements.get('ramses-rf-ui-panel');
    const panel = new Panel();
    panel._tab = 'devices';
    panel._hass = hass;
    panel._data = { accepted: { hgi: true, controller: true }, owners: ['me'], devices: [] };
    cells.innerHTML = panel._renderRow({ device_id: ROOM, enabled: true, in_schema: true, ...row });
    return [...cells.querySelectorAll('[data-action]')].map((b) => b.dataset.action);
  };

  test('has no Disable for a device ramses_cc keeps no record of', () => {
    expect(actions({ status: 'accepted', recorded: false })).toEqual(['remove']);
    expect(actions({ status: 'accepted', recorded: true })).toEqual(['disable', 'remove']);
    expect(actions({ status: 'new', recorded: true })).toEqual(['accept', 'discard']);
  });
});
