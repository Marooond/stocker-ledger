# Range corrected by its own past misses

**Formula:** v = exponentially weighted variance, decay 0.94. For each past day, miss = |return over the timeframe| / sqrt(v x days). q = the value that 80% of those misses stayed under. Corrected volatility = sqrt(v now) x q / 1.1434, where 1.1434 is the 80% edge of the app's Student-t curve with 5 degrees of freedom, scaled to a standard deviation of 1. Final = app^0.65 x corrected^0.35.

**Evidence:** strong for the method in general, untested for this mix. Conformal prediction is reviewed in Angelopoulos and Bates, "A Gentle Introduction to Conformal Prediction and Distribution-Free Uncertainty Quantification", 2021 (https://arxiv.org/abs/2107.07511). Its promise needs days that behave alike, which share prices do not.

**Weaknesses:** its starting point, the exponentially weighted formula, came last in this app's own range test. The 0.35 share is a judgement. For 1 week, neighbouring past misses overlap, so there is less information than the count suggests.
