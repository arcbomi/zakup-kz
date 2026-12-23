Pre-bid review and award verification

Pre-bid review and tariffs:
1. Check the active tariff in the unified 'zakup.gov.kz' supplier cabinet (never use old portals such as 'v3bl.goszakup.gov.kz' or 'goszakup.gov.kz'). After an authorized payment settles, open 'Оплатить услугу', select the tariff, complete 'Акт оказанных услуг', and use 'Оплатить и подписать акт'.
2. Verify bid and performance security, eligibility, and required forms in the live portal before any payment. For ЗЦП, check the electronic wallet and required guarantee. For Открытый конкурс or Тендер, review 'Обеспечение заявки', 'Сведения о квалификации', and 'Соглашение об участии'. Verify rates, dates, and transfer details in the live portal before paying.
3. Extract and review terms affecting scope, delivery, acceptance, payment, penalties, deposits, eligibility, renewal, and customization. Flag incumbent-only licenses, mandatory CMS retention, and SLA or infrastructure costs incompatible with the budget.

Award verification:
1. Run 'zakup-goszakup results <full_lot_number>' (add '--cabinet' or '--save-protocol DIR' for authenticated protocols, winners, and parsed bidder tables). For historical price and competitor intelligence before bidding, run 'zakup-goszakup benchmark --tru <TRU> | --query <TEXT>'. The unified search resolves the public announcement ID, which can differ from the ID in the supplier cabinet. Open the returned URL to inspect the official result document.
2. Manual fallback (if API is unavailable): search '/home/lots?q=<lot_number>', follow the exact lot's announcement link, and inspect 'Информация о победителях', 'Протоколы', and 'Договоры'. Verify the named supplier against the results protocol for that exact lot.
3. Unconfirmed award rule: record empty winner fields as 'award unconfirmed' even when the lot says 'Закупка состоялась' or the application says 'Завершена'. Move a bid to '3_lost/' only after an award protocol confirms a non-win.
4. Protocol timing rule: under Kazakhstan Finance Ministry Order No. 687, paragraphs 419 and 428, the portal automatically compares bids after the RFQ deadline and publishes the protocol after determining the result, with no fixed hour or business-day window. Check the [current procurement rules](https://old.adilet.zan.kz/rus/docs/V2400035238) when advising on timing.
