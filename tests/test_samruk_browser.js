const assert = require('node:assert/strict');
const fs = require('node:fs');
const path = require('node:path');
const test = require('node:test');

const source = fs.readFileSync(
    path.join(__dirname, '..', 'scripts', 'platforms', 'samruk', 'samruk-browser.js'),
    'utf8'
);

test('awaits lot body before closing and retains earlier rows when body stalls', async () => {
    const config = {
        url: 'https://zakup.sk.kz/?adst=ALL&lst=ALL',
        responseTimeout: 100, bodyTimeout: 20, queryTimeout: 200,
        lots: [1, 2], announcementLots: [], announcements: [],
        phrases: [], matches: [], skipIds: [], limit: 10,
    };
    let closed = false;
    let calls = 0;
    const detail = {
        url: () => '',
        isClosed: () => closed,
        waitForResponse: async () => {
            const number = ++calls;
            return {
                ok: () => true,
                json: () => number === 1
                    ? new Promise(resolve => setTimeout(() => {
                        assert.equal(closed, false);
                        resolve({ id: 1 });
                    }, 5))
                    : new Promise(() => {}),
            };
        },
        goto: async () => {},
        close: async () => { closed = true; },
    };
    const page = { context: () => ({ newPage: async () => detail }) };
    const search = eval('(' + source.replace('SEARCH_CONFIG', JSON.stringify(config)) + ')');
    const result = await search(page);
    assert.deepEqual(result.rows, [{ id: 1 }]);
    assert.match(result.error, /response body timeout/);
    assert.equal(closed, true);
});
