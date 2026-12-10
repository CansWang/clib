# gsig: Gaussian displacement CLI

`gsig` (Gaussian sigma) converts an absolute Gaussian CDF change into signed distances
in standard deviations and seconds. It reports both increasing and decreasing
CDF directions, which generally have different magnitudes away from the center.

## Build and run

Requires a C++17 compiler and Boost.Math headers (on Ubuntu, `g++` and
`libboost-dev`). The normal-distribution routines are header-only; no separate
Boost library is linked.

From the repository root:

```sh
make gsig
bin/gsig -s 1e-12 -o 0.4 -d 0.05
```

All three numeric inputs are required. Scientific notation is accepted. Short
options take separate values; long options also support `--option=value`.
Short and long options may be mixed, but each input may appear only once,
including across aliases. Run `bin/gsig -h` for usage.

| Short option | Long alias | Meaning | Range |
| --- | --- | --- | --- |
| `-s` | `--sigma` | Standard deviation in seconds | Finite and greater than zero |
| `-o` | `--offset` | Observation CDF minus 0.5 | Strictly between -0.5 and 0.5 |
| `-d` | `--displacement` | Absolute change in CDF probability | 0 through 1, inclusive |
| `-h` | `--help` | Show usage information | No value |

For example, these long and mixed forms produce the same result:

```sh
bin/gsig --sigma=1e-12 --offset=0.4 --displacement=0.05
bin/gsig -s 1e-12 --offset 0.4 -d 0.05
```

Offset zero means the distribution's center. Offset `0.4` means CDF `0.9`.
Displacement `0.05` means **five percentage points**, taking this observation
to CDF `0.95` in the increasing direction and `0.85` in the decreasing direction.
It is not a relative change of 5% of the starting CDF.

The example prints:

```text
observation_cdf: 0.9
observation_sigma: 1.28155156554
sigma_seconds: 1e-12
offset_cdf: 0.4
displacement_cdf: 0.05

direction    target_cdf         delta_sigma           delta_seconds
increasing   0.95               +0.363302061407       +3.63302061407e-13
decreasing   0.85               -0.245118176051       -2.45118176051e-13
```

## Calculation

Let `Phi` be the standard-normal CDF, `o` the observation offset, `d` the
displacement, and `sigma` the standard deviation in seconds:

```text
p0 = 0.5 + o
z0 = inverse_Phi(p0)
delta_sigma   = inverse_Phi(p0 +/- d) - z0
delta_seconds = sigma * delta_sigma
```

This uses the inverse CDF directly, rather than a local slope approximation.
The sigma distances depend only on the CDF inputs. The supplied standard
deviation scales the corresponding distances in seconds. No mean is needed
because it cancels when subtracting the two positions.

The implementation uses C++17 `long double` with
[Boost.Math normal quantiles](https://www.boost.org/doc/libs/latest/libs/math/doc/html/math_toolkit/dist_ref/dists/normal_dist.html).
It keeps upper-tail probabilities directly for upper-tail quantiles, avoiding
subtraction from an already rounded full CDF. Output has 12 significant digits;
this is a display precision, not a guarantee for inputs near machine limits.
The precision and range of `long double` depend on the compiler and platform.

## Boundaries and failures

- Zero displacement returns zero in both directions.
- A target CDF of exactly 0 or 1 yields `-inf` or `+inf`, respectively.
- A target outside `[0,1]` is shown as `unavailable`; it is never clamped.
  The other direction's result is retained.
- If neither direction is possible, both unavailable rows are printed and
  the command exits with code 2. For example, displacement `1` cannot be
  applied in either direction at any finite observation.
- Malformed, missing, duplicate, unknown, nonfinite, and out-of-range arguments
  produce a diagnostic on stderr and exit code 2.
- Numerical failures produce a diagnostic on stderr and exit code 1, without
  result output. These include a positive displacement too small to resolve,
  and finite time calculations that overflow or underflow the numeric range.
  Infinite results at true probability endpoints are handled separately.

Exit code 0 means at least one mathematical result is available (including an
infinite result), or help was shown. The command runs one calculation at a time;
there is no installation step, batch mode, or JSON interface.

## Tests

```sh
make test-gsig
```

Tests use Python 3's standard library, including the independent
`statistics.NormalDist` implementation for reference values. They cover
symmetry, asymmetric offsets, scaling, probability boundaries, short and long
option aliases, argument errors, and numerical failures.
