async (page) => {
    const config = SEARCH_CONFIG;
    const base = new URL(config.url);
    const api = '/eprocsearch/api/external/';
    const advertPath = api + '4dv3rts';
    const lotPath = api + 'lots';
    const deadline = Date.now() + config.queryTimeout;
    let detailTab;
    function remaining(cap) {
        const time = Math.min(cap, deadline - Date.now());
        if (time <= 0) throw new Error('Samruk query deadline exceeded');
        return time;
    }

    function responseFor(tab, path, method, matches = () => true) {
        return tab.waitForResponse(response => {
            const url = new URL(response.url());
            return url.origin === base.origin && url.pathname === path &&
                response.request().method() === method && matches(response, url);
        }, { timeout: remaining(config.responseTimeout) });
    }

    async function read(response) {
        if (!response.ok()) throw new Error('Samruk-Kazyna HTTP ' + response.status());
        let timer;
        try {
            return await Promise.race([
                response.json(),
                new Promise((_, reject) => {
                    timer = setTimeout(() => reject(new Error('Samruk response body timeout')), remaining(config.bodyTimeout));
                })
            ]);
        } finally {
            clearTimeout(timer);
        }
    }

    async function list(tab, url, path) {
        // A repeated URL needs a reload; changed search routes can reuse the loaded SPA.
        if (tab.url() === url) await tab.goto('about:blank', { timeout: remaining(config.responseTimeout) });
        const expected = new URL(url.replace('/#/', '/')).searchParams;
        const [response] = await Promise.all([
            responseFor(tab, path, 'POST', (response, requestUrl) => {
                const body = response.request().postDataJSON();
                return body.query === expected.get('q') &&
                    body.advertStatus === expected.get('adst') &&
                    body.lotStatus === expected.get('lst') &&
                    (body.tenderSubjectTypes || []).includes('WORKS') === config.worksOnly &&
                    Number(requestUrl.searchParams.get('page')) === Number(expected.get('page')) - 1;
            }),
            tab.goto(url, { waitUntil: 'domcontentloaded', timeout: remaining(config.responseTimeout) })
        ]);
        const data = await read(response);
        if (!Array.isArray(data)) throw new Error('Unexpected Samruk-Kazyna list data');
        return { data, total: Number(response.headers()['x-total-count'] ?? NaN) };
    }

    function takingApplications(row) {
        return Date.parse(row.acceptanceEndDateTime) > Date.now() &&
            (!row.acceptanceBeginDateTime || Date.parse(row.acceptanceBeginDateTime) <= Date.now());
    }

    function searchUrl(tabs, index) {
        base.searchParams.set('tabs', tabs);
        base.searchParams.set('page', String(index));
        return base.origin + '/#/ext?' + base.searchParams;
    }

    function relevant(row, phrase) {
        const tru = row.truHistory || {};
        const words = text => (String(text).toLowerCase().match(/[\p{L}\p{N}]+/gu) || []);
        if (/^\d{6}\.\d{3}\.\d{6}$/.test(phrase)) return tru.code === phrase;
        const terms = words(phrase);
        const searchable = [
            row.nameRu, row.nameKk, row.oktruCategoryNameRu, row.oktruCategoryNameKk,
            tru.ru, tru.kk, tru.briefRu, tru.briefKk, tru.detailRu, tru.detailKk,
            tru.code, row.oktruFullCode, row.addAttributeRu, row.addAttributeKk,
            ...(row.goodsAttributeList || []).flatMap(a => [a.nameRu, a.nameKk])
        ].filter(Boolean).join(' ');
        const available = new Set(words(searchable));
        if (/[\p{L}]/u.test(phrase) && /\d/.test(phrase)) {
            // Model names must match as a contiguous token sequence (BF-80/Q, etc.).
            return (' ' + words(searchable).join(' ') + ' ').includes(' ' + terms.join(' ') + ' ');
        }
        return terms.length > 0 && terms.every(term => available.has(term));
    }

    async function advertDetail(id) {
        const tab = await page.context().newPage();
        try {
            const path = advertPath + '/' + id;
            const url = base.origin + '/#/ext(popup:item/' + id + '/advert)?tabs=advert';
            const [response] = await Promise.all([
                responseFor(tab, path, 'GET'),
                tab.goto(url, { waitUntil: 'domcontentloaded', timeout: remaining(config.responseTimeout) })
            ]);
            return await read(response);
        } finally {
            await tab.close();
        }
    }

    async function advertisedLots(id) {
        const tab = await page.context().newPage();
        const path = advertPath + '/lots/' + id;
        try {
            const url = base.origin + '/#/ext(popup:item/' + id + '/advert)?tabs=advert';
            let [response] = await Promise.all([
                responseFor(tab, path, 'GET'),
                tab.goto(url, { waitUntil: 'domcontentloaded', timeout: remaining(config.responseTimeout) })
            ]);
            const detail = await read(response);
            if (!Array.isArray(detail)) throw new Error('Unexpected Samruk-Kazyna advert lot data');
            const count = Number(response.headers()['x-total-count'] || detail.length);
            for (let index = 2; detail.length < count; index++) {
                const [next] = await Promise.all([
                    responseFor(tab, path, 'GET'),
                    tab.locator('.pagination').getByText(String(index), { exact: true })
                        .first().click({ timeout: 7000 })
                ]);
                const batch = await read(next);
                if (!Array.isArray(batch) || !batch.length) throw new Error("Incomplete advertised lots page");
                detail.push(...batch);
            }
            return detail;
        } finally {
            await tab.close();
        }
    }

    async function findLot(id) {
        if (!detailTab || detailTab.isClosed()) detailTab = await page.context().newPage();
        const url = base.origin + '/#/ext(popup:item/' + id + '/lot)?tabs=lot';
        if (detailTab.url() === url) await detailTab.goto('about:blank', { timeout: remaining(config.responseTimeout) });
        const [response] = await Promise.all([
            responseFor(detailTab, lotPath + '/' + id, 'GET'),
            detailTab.goto(url, { waitUntil: 'domcontentloaded', timeout: remaining(config.responseTimeout) })
        ]);
        return await read(response);
    }

    const rows = [];
    const seen = new Set(config.skipIds);
    const result = (error = null) => ({ rows, error, visited: [...seen] });
    const matches = (row, phrase) => config.matches.length
        ? config.matches.some(term => relevant(row, term))
        : relevant(row, phrase);
    try {
        for (const id of config.lots) rows.push(await findLot(id));
        for (const id of config.announcementLots) {
            for (const lot of await advertisedLots(id)) {
                if (seen.has(lot.id)) continue;
                const detail = { ...lot, ...await findLot(lot.id) };
                if (!config.matches.length || config.matches.some(term => relevant(detail, term))) {
                    rows.push(detail);
                }
                seen.add(lot.id);
            }
        }
        for (const id of config.announcements) rows.push(await advertDetail(id));
        if (config.lots.length || config.announcementLots.length || config.announcements.length) return result();
        function add(row) {
            if (seen.has(row.id)) return;
            seen.add(row.id);
            rows.push(row);
        }

        for (const phrase of config.phrases) {
            base.searchParams.set('q', phrase);
            if (config.allStatus) {
                for (let index = 1, scanned = 0; ; index++) {
                    const { data: adverts, total } = await list(page, searchUrl('advert', index), advertPath + '/filter');
                    for (const advert of adverts) {
                        if (!seen.has(advert.id)) {
                            rows.push(config.details ? { ...advert, ...await advertDetail(advert.id) } : advert);
                            seen.add(advert.id);
                        }
                        if (rows.length >= config.limit) return result();
                    }
                    scanned += adverts.length;
                    if (!adverts.length || scanned >= total) break;
                }
                continue;
            }
            for (let index = 1, scanned = 0; ; index++) {
                const { data: lots, total } = await list(page, searchUrl('lot', index), lotPath + '/filter');
                for (const lot of lots.filter(takingApplications)) {
                    if (seen.has(lot.id)) continue;
                    const detail = { ...lot, ...await findLot(lot.id) };
                    if (!config.worksOnly && !matches(detail, phrase)) {
                        seen.add(lot.id);
                        continue;
                    }
                    add(detail);
                    if (rows.length >= config.limit) return result();
                }
                scanned += lots.length;
                if (!lots.length || scanned >= total) break;
            }
            if (!config.worksOnly) continue;
            for (let index = 1, scanned = 0; ; index++) {
                const { data: adverts, total } = await list(page, searchUrl('advert', index), advertPath + '/filter');
                for (const advert of adverts.filter(takingApplications)) {
                    for (const lot of await advertisedLots(advert.id)) {
                        if (seen.has(lot.id) || (lot.lotStatus && lot.lotStatus !== 'PUBLISHED')) continue;
                        const detail = lot.deliveryLocationRu && (lot.customerNameRu || lot.customer)
                            ? lot
                            : { ...lot, ...await findLot(lot.id) };
                        if (!config.worksOnly && !matches(detail, phrase)) continue;
                        add({
                            ...detail,
                            advertId: advert.id,
                            advertNumber: advert.number,
                            advertNameRu: advert.nameRu,
                            advertNameKk: advert.nameKk,
                            advertStatus: advert.advertStatus,
                            acceptanceBeginDateTime: advert.acceptanceBeginDateTime,
                            acceptanceEndDateTime: advert.acceptanceEndDateTime,
                            tenderType: advert.tenderType,
                            customer: detail.customer || advert.customer,
                            customerNameRu: detail.customerNameRu || advert.customerNameRu,
                        });
                        if (rows.length >= config.limit) return result();
                    }
                }
                scanned += adverts.length;
                if (!adverts.length || scanned >= total) break;
            }
        }
        return result();
    } catch (error) {
        return result(String(error));
    } finally {
        if (detailTab && !detailTab.isClosed()) await detailTab.close();
    }
}
