-- Madison data store views. {P} = project id. Statements are separated by ";" + newline.
-- Ratios follow the dashboard README: averaged as yields over covered weight, then inverted (harmonic).

CREATE OR REPLACE VIEW `{P}.views.company_fundamentals` AS
WITH f AS (
  SELECT cik, tag, kind, frame, val,
         SAFE_CAST(SUBSTR(frame, 3, 4) AS INT64) AS yr,
         SAFE_CAST(SUBSTR(frame, 8, 1) AS INT64) AS qtr
  FROM `{P}.sec.facts`
),
q AS (SELECT cik, tag, yr, qtr, val FROM f WHERE kind = 'Q'),
fy AS (SELECT cik, tag, yr, val FROM f WHERE kind = 'FY'),
q4 AS (  -- companies rarely file a Q4 quarter; derive it as full year minus Q1-Q3
  SELECT fy.cik, fy.tag, fy.yr, 4 AS qtr, fy.val - SUM(q.val) AS val
  FROM fy JOIN q ON q.cik = fy.cik AND q.tag = fy.tag AND q.yr = fy.yr AND q.qtr BETWEEN 1 AND 3
  GROUP BY fy.cik, fy.tag, fy.yr, fy.val
  HAVING COUNT(DISTINCT q.qtr) = 3
),
allq AS (
  SELECT cik, tag, yr, qtr, val FROM q
  UNION ALL
  SELECT q4.cik, q4.tag, q4.yr, q4.qtr, q4.val FROM q4
  LEFT JOIN q USING (cik, tag, yr, qtr) WHERE q.val IS NULL
),
ranked AS (
  SELECT *, yr * 4 + qtr AS k, ROW_NUMBER() OVER (PARTITION BY cik, tag ORDER BY yr * 4 + qtr DESC) AS rn FROM allq
),
ttm AS (
  SELECT cik, tag,
    IF(COUNTIF(rn <= 4) = 4 AND MAX(IF(rn = 1, k, NULL)) - MAX(IF(rn = 4, k, NULL)) = 3, SUM(IF(rn <= 4, val, 0)), NULL) AS ttm,
    IF(COUNTIF(rn BETWEEN 5 AND 8) = 4 AND MAX(IF(rn = 5, k, NULL)) - MAX(IF(rn = 8, k, NULL)) = 3 AND MAX(IF(rn = 4, k, NULL)) - MAX(IF(rn = 5, k, NULL)) = 1,
       SUM(IF(rn BETWEEN 5 AND 8, val, 0)), NULL) AS ttm_prior,
    MAX(IF(rn = 1, k, NULL)) AS latest_k
  FROM ranked GROUP BY cik, tag
),
lastfy AS (
  SELECT cik, tag, ARRAY_AGG(val ORDER BY yr DESC LIMIT 1)[OFFSET(0)] AS fy_val,
         ARRAY_AGG(val ORDER BY yr DESC LIMIT 2)[SAFE_OFFSET(1)] AS fy_prior
  FROM fy GROUP BY cik, tag
),
dur AS (
  SELECT cik, tag, COALESCE(ttm.ttm, lastfy.fy_val) AS v, COALESCE(ttm.ttm_prior, IF(ttm.ttm IS NULL, lastfy.fy_prior, NULL)) AS v_prior
  FROM lastfy FULL JOIN ttm USING (cik, tag)
),
inst AS (
  SELECT cik, tag, ARRAY_AGG(val ORDER BY frame DESC LIMIT 1)[OFFSET(0)] AS v
  FROM f WHERE kind = 'I' GROUP BY cik, tag
),
p AS (
  SELECT cik,
    COALESCE(MAX(IF(tag='Revenues', v, NULL)), MAX(IF(tag='RevenueFromContractWithCustomerExcludingAssessedTax', v, NULL)), MAX(IF(tag='SalesRevenueNet', v, NULL)), MAX(IF(tag='RevenuesNetOfInterestExpense', v, NULL))) AS revenue,
    COALESCE(MAX(IF(tag='Revenues', v_prior, NULL)), MAX(IF(tag='RevenueFromContractWithCustomerExcludingAssessedTax', v_prior, NULL)), MAX(IF(tag='SalesRevenueNet', v_prior, NULL)), MAX(IF(tag='RevenuesNetOfInterestExpense', v_prior, NULL))) AS revenue_prior,
    MAX(IF(tag='NetIncomeLoss', v, NULL)) AS net_income,
    MAX(IF(tag='OperatingIncomeLoss', v, NULL)) AS operating_income,
    COALESCE(MAX(IF(tag='DepreciationDepletionAndAmortization', v, NULL)), MAX(IF(tag='DepreciationAndAmortization', v, NULL)), MAX(IF(tag='DepreciationAmortizationAndAccretionNet', v, NULL))) AS d_and_a,
    MAX(IF(tag='NetCashProvidedByUsedInOperatingActivities', v, NULL)) AS cfo,
    MAX(IF(tag='PaymentsToAcquirePropertyPlantAndEquipment', v, NULL)) AS capex,
    COALESCE(MAX(IF(tag='PaymentsOfDividendsCommonStock', v, NULL)), MAX(IF(tag='PaymentsOfDividends', v, NULL))) AS dividends,
    MAX(IF(tag='InterestIncomeExpenseNet', v, NULL)) AS net_interest_income,
    COALESCE(MAX(IF(tag='ProvisionForCreditLosses', v, NULL)), MAX(IF(tag='ProvisionForLoanLeaseAndOtherLosses', v, NULL))) AS provision
  FROM dur GROUP BY cik
),
b AS (
  SELECT cik,
    MAX(IF(tag='Assets', v, NULL)) AS assets,
    COALESCE(MAX(IF(tag='StockholdersEquity', v, NULL)), MAX(IF(tag='StockholdersEquityIncludingPortionAttributableToNoncontrollingInterest', v, NULL))) AS equity,
    IFNULL(MAX(IF(tag='CashAndCashEquivalentsAtCarryingValue', v, NULL)), 0) + IFNULL(MAX(IF(tag='ShortTermInvestments', v, NULL)), 0) AS cash,
    COALESCE(MAX(IF(tag='LongTermDebt', v, NULL)), IFNULL(MAX(IF(tag='LongTermDebtNoncurrent', v, NULL)), 0) + IFNULL(MAX(IF(tag='LongTermDebtCurrent', v, NULL)), 0))
      + IFNULL(MAX(IF(tag='ShortTermBorrowings', v, NULL)), 0) AS debt,
    MAX(IF(tag='Deposits', v, NULL)) AS deposits,
    MAX(IF(tag='LoansAndLeasesReceivableNetReportedAmount', v, NULL)) AS loans,
    COALESCE(MAX(IF(tag='EntityCommonStockSharesOutstanding', v, NULL)), MAX(IF(tag='CommonStockSharesOutstanding', v, NULL))) AS shares
  FROM inst GROUP BY cik
),
px AS (
  SELECT ticker, ARRAY_AGG(STRUCT(close, date) ORDER BY date DESC LIMIT 1)[OFFSET(0)] AS last
  FROM `{P}.market.prices` GROUP BY ticker
)
SELECT c.cik, c.ticker, c.name, c.sic, c.sic_description, c.is_bank,
  px.last.close AS price, px.last.date AS price_date, b.shares,
  px.last.close * b.shares AS market_cap,
  p.revenue, p.revenue_prior, p.net_income, p.operating_income, p.d_and_a,
  p.operating_income + IFNULL(p.d_and_a, 0) AS ebitda,
  p.cfo, p.capex, p.cfo - IFNULL(p.capex, 0) AS fcf, p.dividends,
  b.assets, b.equity, b.cash, b.debt, b.debt - b.cash AS net_debt,
  px.last.close * b.shares + b.debt - b.cash AS enterprise_value,
  p.net_interest_income, p.provision, b.deposits, b.loans
FROM `{P}.ref.companies` c
LEFT JOIN p USING (cik) LEFT JOIN b USING (cik) LEFT JOIN px ON px.ticker = c.ticker;

CREATE OR REPLACE VIEW `{P}.views.latest_filings` AS
SELECT * EXCEPT (rn) FROM (
  SELECT *, ROW_NUMBER() OVER (PARTITION BY fund ORDER BY report_date DESC, loaded_at DESC) rn
  FROM `{P}.etf.filings` WHERE status = 'loaded'
) WHERE rn = 1;

CREATE OR REPLACE VIEW `{P}.views.fund_lookthrough` AS
SELECT h.fund, h.report_date, h.name, h.title, h.ticker AS holding_ticker, h.cusip, h.asset_cat, h.country,
  h.pct_val AS weight_pct, h.value_usd, m.cik, cf.ticker, cf.is_bank,
  cf.market_cap, cf.net_income, cf.revenue, cf.revenue_prior, cf.equity, cf.assets, cf.fcf, cf.dividends,
  cf.ebitda, cf.operating_income, cf.enterprise_value, cf.net_debt, cf.net_interest_income, cf.loans, cf.deposits, cf.provision,
  (h.asset_cat = 'EC' AND cf.net_income IS NOT NULL AND cf.market_cap > 0) AS has_sec_data
FROM `{P}.etf.holdings` h
JOIN `{P}.views.latest_filings` lf ON lf.fund = h.fund AND lf.accession = h.accession
LEFT JOIN `{P}.ref.security_map` m ON (m.holding_ticker = UPPER(h.ticker)) OR (h.ticker IS NULL AND m.holding_ticker IS NULL AND m.holding_name = h.name)
LEFT JOIN `{P}.views.company_fundamentals` cf ON cf.cik = m.cik;

CREATE OR REPLACE VIEW `{P}.views.fund_top_holdings` AS
SELECT fund, ticker, name, weight_pct, has_sec_data, ROW_NUMBER() OVER (PARTITION BY fund ORDER BY weight_pct DESC) AS rnk FROM (
  SELECT fund, ANY_VALUE(COALESCE(ticker, holding_ticker)) AS ticker, ANY_VALUE(name) AS name, SUM(weight_pct) AS weight_pct, LOGICAL_OR(has_sec_data) AS has_sec_data
  FROM `{P}.views.fund_lookthrough` GROUP BY fund, COALESCE(ticker, holding_ticker, name)
);

CREATE OR REPLACE VIEW `{P}.views.fund_summary` AS
WITH lt AS (
  SELECT *, IF(has_sec_data, weight_pct, 0) AS w FROM `{P}.views.fund_lookthrough`
),
agg AS (
  SELECT fund,
    ANY_VALUE(report_date) AS holdings_as_of, COUNT(*) AS n_holdings,
    SUM(IF(asset_cat = 'EC', weight_pct, 0)) AS equity_weight_pct,
    SUM(w) AS covered_weight_pct,
    COUNTIF(has_sec_data) AS names_with_sec,
    SAFE_DIVIDE(SUM(w * net_income / market_cap), SUM(w)) AS e_p,
    SAFE_DIVIDE(SUM(IF(equity IS NOT NULL, w * equity / market_cap, NULL)), SUM(IF(equity IS NOT NULL, w, 0))) AS b_p,
    SAFE_DIVIDE(SUM(IF(revenue IS NOT NULL, w * revenue / market_cap, NULL)), SUM(IF(revenue IS NOT NULL, w, 0))) AS s_p,
    SAFE_DIVIDE(SUM(IF(fcf IS NOT NULL, w * fcf / market_cap, NULL)), SUM(IF(fcf IS NOT NULL, w, 0))) AS fcf_p,
    SAFE_DIVIDE(SUM(w * IFNULL(dividends, 0) / market_cap), SUM(w)) AS div_p,
    SAFE_DIVIDE(SUM(IF(NOT IFNULL(is_bank, FALSE) AND enterprise_value > 0 AND ebitda IS NOT NULL, w * ebitda / enterprise_value, NULL)),
                SUM(IF(NOT IFNULL(is_bank, FALSE) AND enterprise_value > 0 AND ebitda IS NOT NULL, w, 0))) AS ebitda_ev,
    SAFE_DIVIDE(SUM(IF(NOT IFNULL(is_bank, FALSE) AND enterprise_value > 0 AND operating_income IS NOT NULL, w * operating_income / enterprise_value, NULL)),
                SUM(IF(NOT IFNULL(is_bank, FALSE) AND enterprise_value > 0 AND operating_income IS NOT NULL, w, 0))) AS ebit_ev,
    SAFE_DIVIDE(SUM(IF(assets IS NOT NULL, w * assets / market_cap, NULL)), SUM(IF(assets IS NOT NULL, w, 0))) AS a_p,
    SAFE_DIVIDE(SUM(IF(revenue IS NOT NULL AND revenue_prior > 0, w * revenue / market_cap, 0)), SUM(IF(revenue IS NOT NULL AND revenue_prior > 0, w * revenue_prior / market_cap, 0))) - 1 AS revenue_growth,
    SAFE_DIVIDE(SUM(IF(NOT IFNULL(is_bank, FALSE) AND ebitda IS NOT NULL AND net_debt IS NOT NULL, w * net_debt / market_cap, 0)),
                SUM(IF(NOT IFNULL(is_bank, FALSE) AND ebitda IS NOT NULL AND net_debt IS NOT NULL, w * ebitda / market_cap, 0))) AS net_debt_ebitda,
    SAFE_DIVIDE(SUM(IF(is_bank, w, 0)), SUM(w)) AS bank_share,
    SAFE_DIVIDE(SUM(IF(is_bank, w * net_interest_income / market_cap, 0)), SUM(IF(is_bank AND net_interest_income IS NOT NULL, w * assets / market_cap, 0))) AS bank_nii_assets,
    SAFE_DIVIDE(SUM(IF(is_bank AND deposits > 0, w * loans / market_cap, 0)), SUM(IF(is_bank AND deposits > 0 AND loans IS NOT NULL, w * deposits / market_cap, 0))) AS bank_loans_deposits,
    SAFE_DIVIDE(SUM(IF(is_bank AND loans > 0, w * provision / market_cap, 0)), SUM(IF(is_bank AND loans > 0 AND provision IS NOT NULL, w * loans / market_cap, 0))) AS bank_provision_loans,
    SAFE_DIVIDE(SUM(IF(is_bank, w * net_income / market_cap, 0)), SUM(IF(is_bank AND equity > 0, w * equity / market_cap, 0))) AS bank_roe,
    SAFE_DIVIDE(SUM(w * net_income / market_cap), SUM(IF(revenue IS NOT NULL, w * revenue / market_cap, 0))) AS net_margin,
    SAFE_DIVIDE(SUM(IF(revenue IS NOT NULL AND assets > 0, w * revenue / market_cap, 0)), SUM(IF(revenue IS NOT NULL AND assets > 0, w * assets / market_cap, 0))) AS asset_turnover
  FROM lt GROUP BY fund
),
top5 AS (
  SELECT fund, STRING_AGG(COALESCE(ticker, LEFT(name, 18)), ', ' ORDER BY rnk) AS top5 FROM `{P}.views.fund_top_holdings` WHERE rnk <= 5 GROUP BY fund
),
st AS (
  SELECT fund, ARRAY_AGG(status ORDER BY loaded_at DESC LIMIT 1)[OFFSET(0)] AS last_status FROM `{P}.etf.filings` GROUP BY fund
)
SELECT f.ticker, f.category, f.grp, f.asset_class, f.top100_rank,
  lf.report_date AS holdings_as_of, lf.net_assets, a.n_holdings,
  a.equity_weight_pct, SAFE_DIVIDE(a.covered_weight_pct, a.equity_weight_pct) AS sec_coverage, a.names_with_sec,
  IF(a.e_p > 0, 1 / a.e_p, NULL) AS pe, IF(a.b_p > 0, 1 / a.b_p, NULL) AS pb, IF(a.s_p > 0, 1 / a.s_p, NULL) AS ps,
  IF(a.ebitda_ev > 0, 1 / a.ebitda_ev, NULL) AS ev_ebitda, IF(a.ebit_ev > 0, 1 / a.ebit_ev, NULL) AS ev_ebit,
  a.e_p AS earnings_yield, a.fcf_p AS fcf_yield, a.div_p AS dividend_yield,
  SAFE_DIVIDE(a.e_p, a.b_p) AS roe, a.net_margin, a.asset_turnover, SAFE_DIVIDE(a.a_p, a.b_p) AS leverage, SAFE_DIVIDE(a.e_p, a.a_p) AS roa,
  a.revenue_growth, a.net_debt_ebitda,
  a.bank_share, a.bank_nii_assets, a.bank_loans_deposits, a.bank_provision_loans, a.bank_roe,
  t.top5, COALESCE(IF(lf.fund IS NULL, NULL, 'loaded'), st.last_status, 'not loaded yet') AS holdings_status
FROM `{P}.ref.funds` f
LEFT JOIN `{P}.views.latest_filings` lf ON lf.fund = f.ticker
LEFT JOIN agg a ON a.fund = f.ticker
LEFT JOIN top5 t ON t.fund = f.ticker
LEFT JOIN st ON st.fund = f.ticker;

CREATE OR REPLACE VIEW `{P}.views.company_owners` AS
SELECT cik, ticker, ANY_VALUE(name) AS name, fund, ANY_VALUE(report_date) AS report_date, SUM(weight_pct) AS weight_pct, SUM(value_usd) AS value_usd
FROM `{P}.views.fund_lookthrough` WHERE cik IS NOT NULL GROUP BY cik, ticker, fund
