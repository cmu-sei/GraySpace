/**
 * GRAYSPACE_BASE_PATH in the browser: the server rewrites index.html's <base href>, and the API's
 * and websockets' addresses follow it (services/api.ts).
 */
export {};

type ApiModule = typeof import('./api');

function loadWithBase(href: string | null): ApiModule {
  document.head.querySelectorAll('base').forEach((b) => b.remove());
  if (href !== null) {
    const base = document.createElement('base');
    base.setAttribute('href', href);
    document.head.appendChild(base);
  }
  let api: ApiModule | undefined;
  jest.isolateModules(() => {
    api = require('./api');
  });
  return api!;
}

describe('the base path', () => {
  const wsUrl = process.env.REACT_APP_WS_URL;

  beforeEach(() => {
    delete process.env.REACT_APP_WS_URL;
  });

  afterEach(() => {
    document.head.querySelectorAll('base').forEach((b) => b.remove());
    if (wsUrl === undefined) delete process.env.REACT_APP_WS_URL;
    else process.env.REACT_APP_WS_URL = wsUrl;
  });

  it('is empty at the root of the host', () => {
    for (const href of ['/', null]) {
      const api = loadWithBase(href);
      expect(api.BASE_PATH).toBe('');
      expect(api.API_BASE_URL).toBe('');
      expect(api.websocketOrigin()).toBe(`ws://${window.location.host}`);
    }
  });

  it("puts the API and the websockets under the server's base path", () => {
    const api = loadWithBase('/grayspace/');
    expect(api.BASE_PATH).toBe('/grayspace');
    expect(api.API_BASE_URL).toBe('/grayspace');
    expect(api.websocketOrigin()).toBe(`ws://${window.location.host}/grayspace`);
    expect(api.websocketBase()).toBe(`ws://${window.location.host}/grayspace`);
  });
});
