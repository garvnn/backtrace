import { day } from '../format.js';

const NAMES = {
  full: { title: 'Full record', why: 'Everything since recording began, software defects included.' },
  guarded: { title: 'Since September', why: 'From the day repeated orders became impossible. One defect remained: META was blocked.' },
};

/** Which period the study's numbers are for. Applies to everything below it. */
export function WindowPicker({ windows, value, onChange }) {
  const chosen = windows.find((w) => w.key === value) ?? windows[0];
  return (
    <div className="picker">
      <div role="radiogroup" aria-label="Period" className="segments">
        {windows.map((w) => (
          <label key={w.key} className={w === chosen ? 'chosen' : undefined}>
            <input type="radio" name="window" className="sr-only" checked={w === chosen} onChange={() => onChange(w.key)} />
            {NAMES[w.key]?.title ?? w.window}
          </label>
        ))}
      </div>
      <p>{day(chosen.start)} to {day(chosen.end)}, {chosen.sessions_compared} sessions. {NAMES[chosen.key]?.why}</p>
    </div>
  );
}

export const chosenWindow = (study, key) => study.windows.find((w) => w.key === key) ?? study.windows[0];
