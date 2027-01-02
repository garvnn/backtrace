// A short form of docs/incidents.md. Change both together.

export const INCIDENTS = [
  {
    when: 'July 7, 2026', title: 'Four holdings bought twice', effect: 'july_7_rebuy',
    what: 'Alpaca returned an empty list of holdings for an account that held six. The program took that as having sold everything and bought four of them again, for $39,644.',
    now: 'A holding that disappears without a sale is treated as a bad reading, and that stock is not traded.',
  },
  {
    when: 'May 2026 to January 2027', title: 'META not traded for months', effect: 'meta_blocked',
    what: 'Five order records were deleted, most likely with the delete button on the old dashboard. The program decided from its own records, so it believed it had already bought META and skipped 83 buy signals.',
    now: 'Decisions come from what the broker says is held. Records cannot be deleted. Buying META again is on hold until a person decides.',
  },
  {
    when: 'March 17, 2026', title: 'One order sent twice', effect: 'double_submit',
    what: 'A second run the same evening did not see that the first order was still waiting for the open. Where that first order came from is not established.',
    now: 'Waiting orders are checked, and each order has an ID that the broker accepts only once.',
  },
  {
    when: 'Until August 10, 2026', title: 'Purchases sized on borrowed money', effect: 'margin_sizing',
    what: "Order sizes were based on the account's borrowing limit instead of its cash, which the backtest does not do.",
    now: 'Live and backtest use the same sizing code, limited to cash.',
  },
  {
    when: 'August 2026', title: 'Test suite placed real paper orders', effect: 'test_orders',
    what: 'A test file bought one share each time the tests ran, four times in all.',
    now: 'The file is gone, and tests run without broker keys.',
  },
  {
    when: 'June 11, 2026', title: 'One session with no run', effect: null,
    what: 'Nothing ran that evening, and nobody noticed until January. No signal had changed, so no trade was missed. The records do not say why it did not run.',
    now: 'Every session gets a row even if nothing ran, the scheduler is restarted if it stops, and a missed run is emailed to the owner.',
  },
];
