import { suggestId } from './suggestId';

const ID = /^[a-z][a-z0-9]{0,3}$/;

describe('suggestId', () => {
  it('takes the initials of two or more words, at most four', () => {
    expect(suggestId('Exercise Bravo')).toBe('eb');
    expect(suggestId('Red Team Lab')).toBe('rtl');
    expect(suggestId('cyber-range_north.east')).toBe('crne');
    expect(suggestId('One Two Three Four Five Six')).toBe('ottf');
    expect(suggestId('  Exercise   Bravo  ')).toBe('eb');
    expect(suggestId('Exercise 2')).toBe('e2');
  });

  it('takes the first four letters and digits of a single word', () => {
    expect(suggestId('Exercise')).toBe('exer');
    expect(suggestId('Lab')).toBe('lab');
    expect(suggestId('EX2')).toBe('ex2');
    expect(suggestId("O'Brien")).toBe('obri');
    expect(suggestId('Übung')).toBe('ubun');
  });

  it('drops leading digits, and is empty when nothing is left', () => {
    expect(suggestId('2026 Spring Exercise')).toBe('se');
    expect(suggestId('2026exercise')).toBe('exer');
    expect(suggestId('42')).toBe('');
    expect(suggestId('20 26')).toBe('');
    expect(suggestId('')).toBe('');
    expect(suggestId(' — ')).toBe('');
  });

  it('adds a digit to a taken ID shorter than four characters', () => {
    expect(suggestId('Exercise Bravo', ['eb'])).toBe('eb2');
    expect(suggestId('Exercise Bravo', new Set(['eb', 'eb2', 'eb3']))).toBe('eb4');
    expect(suggestId('Lab', ['lab'])).toBe('lab2');
  });

  it('swaps the last character of a taken four-character ID for a digit', () => {
    expect(suggestId('Exercise', ['exer'])).toBe('exe2');
    expect(suggestId('Exercise', ['exer', 'exe2'])).toBe('exe3');
  });

  it('gives the taken ID when every digit is taken too', () => {
    const taken = ['eb', ...[2, 3, 4, 5, 6, 7, 8, 9].map((n) => `eb${n}`)];
    expect(suggestId('Exercise Bravo', taken)).toBe('eb');
  });

  it('only suggests IDs the server accepts', () => {
    for (const name of ['Exercise Bravo', 'Exercise', 'A', '9 Lives Lab', 'x-1', 'ÀB çd', 'Exercise 2 2 2 2']) {
      for (const taken of [[], [suggestId(name)]]) expect(suggestId(name, taken)).toMatch(ID);
    }
  });
});
