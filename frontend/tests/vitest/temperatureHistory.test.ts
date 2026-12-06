// The chart history is recorded from every base-thread snapshot by the
// store itself: no chart starts or stops it, so one chart unmounting
// (a second panel, a floating window, a layout change) cannot freeze
// the others.
import { createPinia, setActivePinia } from 'pinia';
import { nextTick } from 'vue';
import { beforeEach, describe, expect, it, vi } from 'vitest';

vi.mock('../../src/facades/temperatureFacade', () => ({ temperatureFacade: { setTarget: vi.fn() } }));

import { useBaseThreadStore } from '../../src/stores/baseThread';
import { useTemperatureStore } from '../../src/stores/temperatureStore';
import { ReadingSet, SensorReading } from '../../src/entities/temperature';

describe('temperature history', () => {
  beforeEach(() => setActivePinia(createPinia()));

  it('gets one point per snapshot, with no chart mounted', async () => {
    const base = useBaseThreadStore();
    const store = useTemperatureStore();
    expect(store.history).toHaveLength(0); // no readings yet: nothing recorded
    expect('start' in store).toBe(false);
    for (const t of [20, 21, 22]) {
      base.readings = new ReadingSet([new SensorReading({ id: 'host', actualCelsius: t })]);
      await nextTick();
    }
    expect(store.history.map((p) => p.sensors.host.actual)).toEqual([20, 21, 22]);
  });
});
