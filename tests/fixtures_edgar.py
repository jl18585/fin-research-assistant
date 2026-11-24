"""A hand-written page in the shape of an EDGAR inline-XBRL 10-Q.  SYNTHETIC:
it reproduces the markup patterns (nested divs and spans, "$" and ")" in their
own cells, colspans, layout tables, hidden XBRL header), not a real filing."""

HTML = """<html><head><title>acme-20230401</title></head><body>
<div style="display:none"><ix:header><ix:hidden>0001234567 false Q1</ix:hidden></ix:header></div>
<div><span style="font-weight:700">UNITED STATES SECURITIES AND EXCHANGE COMMISSION</span></div>
<div><span>FORM 10-Q</span></div>
<table><tr><td>&#9746;</td><td>QUARTERLY REPORT PURSUANT TO SECTION 13 OR 15(d)</td></tr></table>
<div><a href="#toc">Table of Contents</a></div>
<table>
 <tr><td>Item 1.</td><td>Financial Statements</td><td>4</td></tr>
 <tr><td>Item 2.</td><td>Management&#8217;s Discussion and Analysis</td><td>21</td></tr>
</table>
<div><span>PART I. FINANCIAL INFORMATION</span></div>
<div><span>ITEM 1. FINANCIAL STATEMENTS</span></div>
<div><span>Acme Corp</span></div>
<div><span>Condensed Consolidated Statements of Operations</span></div>
<div><table>
 <tr><td></td><td colspan="6">Three Months Ended</td></tr>
 <tr><td></td><td colspan="3">April 1, 2023</td><td colspan="3">March 26, 2022</td></tr>
 <tr><td></td><td colspan="6">(In millions, except per share amounts)</td></tr>
 <tr><td>Net revenue</td><td>$</td><td>5,353</td><td></td><td>$</td><td>5,887</td><td></td></tr>
 <tr><td>Cost of sales</td><td colspan="2">2,689</td><td></td><td colspan="2">2,883</td><td></td></tr>
 <tr><td>Accumulated depreciation</td><td colspan="2"><span>(1,593</span><span>)</span></td><td></td><td colspan="2"><span>(1,507</span><span>)</span></td><td></td></tr>
 <tr><td>Operating income (loss)</td><td>$</td><td>(145</td><td>)</td><td>$</td><td>951</td><td></td></tr>
</table></div>
<div><span>4</span></div>
<div><span>ITEM 2. MANAGEMENT&#8217;S DISCUSSION AND ANALYSIS</span></div>
<div><span>Net revenue for the three months ended April 1, 2023 was $5.4 billion, a decrease of <span>9</span><span>%</span>.</span>
<span> The decrease was driven by lower Client segment revenue.</span></div>
<table><tr><td>&#8226;</td><td>lower processor shipments;</td></tr><tr><td>&#8226;</td><td>a weak PC market.</td></tr></table>
<div><span>PART II. OTHER INFORMATION</span></div>
<div><span>ITEM 1. LEGAL PROCEEDINGS</span></div>
<div><span>For a discussion of our legal proceedings, see Note 12.</span></div>
<div><span>ITEM 2. UNRE</span><span>GISTERED SALES OF EQUITY SECURITIES</span></div>
<div><span>We repurchased </span><ix:nonFraction name="x">1.2</ix:nonFraction><span> million shares</span><span>.</span><br/>No shares were sold.</div>
</body></html>"""
