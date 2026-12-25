# Closeness to the 52-week high

**Formula:** nearness = price now / highest close in the last 252 trading days. Shares in each market are ranked by it, and the rank is spread evenly from -1.5 to +1.5.

**Evidence:** mixed. George and Hwang, "The 52-Week High and Momentum Investing", Journal of Finance, 2004, reported that this measure explained much of the profit from momentum in US shares from 1963 to 2001 (https://doi.org/10.1111/j.1540-6261.2004.00695.x). This app's own test of the same idea on its 51 shares did not pass (research/direction_results_51.json).

**Weaknesses:** it overlaps with the Trend factor. Like momentum, it can lose heavily when a fallen market rebounds. The published result is old, covers thousands of shares and leaves out trading costs.
