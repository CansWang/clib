#include <boost/math/distributions/normal.hpp>

#include <cerrno>
#include <cmath>
#include <cstdlib>
#include <iomanip>
#include <iostream>
#include <limits>
#include <optional>
#include <sstream>
#include <stdexcept>
#include <string>

namespace {

class InputError : public std::runtime_error {
public:
    using std::runtime_error::runtime_error;
};

struct Inputs {
    long double sigma;
    long double offset;
    long double displacement;
};

struct Result {
    const char* direction;
    long double target_cdf;
    bool available;
    long double delta_sigma;
    long double delta_seconds;
};

void print_help() {
    std::cout << R"(Usage: gsig -s SECONDS -o OFFSET -d FRACTION

Convert an absolute Gaussian CDF change into signed sigma distances and seconds.
Both increasing and decreasing CDF directions are reported.

Options:
  -s, --sigma SECONDS          Positive, finite standard deviation in seconds.
  -o, --offset OFFSET          CDF minus 0.5; must satisfy -0.5 < OFFSET < 0.5.
                              Zero means the center; 0.1 means CDF 0.6.
  -d, --displacement FRACTION  Absolute CDF change in [0,1]. 0.01 means one
                              percentage point, not a relative percentage change.
  -h, --help                  Show this help and exit.

Numbers may use scientific notation. All three numeric options are required.
Short-option values follow a space; long options also accept --option=value.
Short and long options may be mixed, but each numeric option may appear once.

With Phi the standard-normal CDF and p = 0.5 + offset:
  delta_sigma   = inverse_Phi(p +/- displacement) - inverse_Phi(p)
  delta_seconds = sigma * delta_sigma
The sigma distance is independent of sigma; sigma scales the time displacement.

Target CDF 0 or 1 gives signed infinity. Targets outside [0,1] are unavailable;
the other direction is retained. Output uses 12 significant digits.

Example:
  gsig -s 1e-12 -o 0.4 -d 0.05
  Increasing: +0.363302061407 sigma; decreasing: -0.245118176051 sigma.

Exit codes:
  0  At least one direction has a result (including infinity), or help shown.
  2  Invalid arguments, or neither direction is possible.
  1  Numerical failure, including a nonzero shift too small to resolve.
)";
}

long double parse_number(const std::string& text, const std::string& option) {
    char* end = nullptr;
    errno = 0;
    const long double value = std::strtold(text.c_str(), &end);
    if (end == text.c_str() || *end != '\0' || !std::isfinite(value)) {
        throw InputError(option + " requires a finite number");
    }
    if (errno == ERANGE) {
        throw InputError(option + " is outside the supported numeric range");
    }
    return value;
}

Inputs parse_arguments(int argc, char* argv[]) {
    std::optional<long double> sigma;
    std::optional<long double> offset;
    std::optional<long double> displacement;

    for (int i = 1; i < argc; ++i) {
        std::string option = argv[i];
        const auto equals = option.compare(0, 2, "--") == 0
                                ? option.find('=')
                                : std::string::npos;
        const std::string name = option.substr(0, equals);
        std::optional<long double>* destination = nullptr;
        if (name == "-s" || name == "--sigma") {
            destination = &sigma;
        } else if (name == "-o" || name == "--offset") {
            destination = &offset;
        } else if (name == "-d" || name == "--displacement") {
            destination = &displacement;
        } else {
            throw InputError("unknown option: " + name);
        }
        if (destination->has_value()) {
            throw InputError("duplicate option: " + name);
        }

        std::string value;
        if (equals != std::string::npos) {
            value = option.substr(equals + 1);
        } else if (i + 1 < argc) {
            value = argv[++i];
        } else {
            throw InputError("missing value for " + name);
        }
        *destination = parse_number(value, name);
    }

    if (!sigma || !offset || !displacement) {
        throw InputError("-s/--sigma, -o/--offset, and -d/--displacement are required");
    }
    if (*sigma <= 0) {
        throw InputError("-s/--sigma must be greater than zero (in seconds)");
    }
    if (*offset <= -0.5L || *offset >= 0.5L) {
        throw InputError("-o/--offset must be strictly between -0.5 and 0.5");
    }
    if (*displacement < 0 || *displacement > 1) {
        throw InputError("-d/--displacement must be in [0,1]");
    }
    return {*sigma, *offset, *displacement};
}

long double normal_quantile(long double lower, long double upper) {
    if (lower <= 0 || upper <= 0) {
        throw std::runtime_error("target probability is too small to resolve");
    }
    const boost::math::normal_distribution<long double> normal;
    // Keep the upper tail directly instead of subtracting a rounded CDF from 1.
    return lower <= upper
               ? boost::math::quantile(normal, lower)
               : boost::math::quantile(boost::math::complement(normal, upper));
}

Result calculate(const Inputs& inputs, int sign, long double observation_sigma) {
    const long double signed_displacement = sign * inputs.displacement;
    const long double target_offset = inputs.offset + signed_displacement;
    const long double target_cdf = 0.5L + target_offset;
    Result result{sign > 0 ? "increasing" : "decreasing", target_cdf, true, 0, 0};

    if (target_offset < -0.5L || target_offset > 0.5L) {
        result.available = false;
        return result;
    }
    if (inputs.displacement == 0) {
        return result;
    }
    if (target_offset == -0.5L || target_offset == 0.5L) {
        result.delta_sigma = std::copysign(
            std::numeric_limits<long double>::infinity(), target_offset);
        result.delta_seconds = result.delta_sigma;
        return result;
    }

    // Apply the change directly to both tails so small tail changes survive
    // even when the full CDF cannot represent them as accurately.
    const long double lower = (0.5L + inputs.offset) + signed_displacement;
    const long double upper = (0.5L - inputs.offset) - signed_displacement;
    result.delta_sigma = normal_quantile(lower, upper) - observation_sigma;
    if (!std::isfinite(result.delta_sigma) || sign * result.delta_sigma <= 0) {
        throw std::runtime_error(std::string(result.direction) +
                                 " displacement is too small to resolve reliably");
    }
    result.delta_seconds = inputs.sigma * result.delta_sigma;
    if (!std::isfinite(result.delta_seconds) || result.delta_seconds == 0 ||
        std::fpclassify(result.delta_seconds) == FP_SUBNORMAL) {
        throw std::runtime_error(std::string(result.direction) +
                                 " time displacement overflows or underflows");
    }
    return result;
}

std::string format_number(long double value, bool signed_value = false) {
    std::ostringstream stream;
    stream << std::setprecision(12);
    if (signed_value && value != 0) {
        stream << std::showpos;
    }
    stream << (value == 0 ? 0.0L : value);
    return stream.str();
}

void print_result(const Result& result) {
    std::cout << std::left << std::setw(13) << result.direction
              << std::setw(19) << format_number(result.target_cdf)
              << std::setw(22)
              << (result.available ? format_number(result.delta_sigma, true) : "unavailable")
              << (result.available ? format_number(result.delta_seconds, true) : "unavailable")
              << '\n';
}

}  // namespace

int main(int argc, char* argv[]) {
    for (int i = 1; i < argc; ++i) {
        const std::string argument = argv[i];
        if (argument == "--help" || argument == "-h") {
            print_help();
            return 0;
        }
    }

    try {
        const Inputs inputs = parse_arguments(argc, argv);
        const long double observation_cdf = 0.5L + inputs.offset;
        const long double observation_sigma =
            normal_quantile(observation_cdf, 0.5L - inputs.offset);
        const Result increasing = calculate(inputs, 1, observation_sigma);
        const Result decreasing = calculate(inputs, -1, observation_sigma);

        std::cout << "observation_cdf: " << format_number(observation_cdf) << '\n'
                  << "observation_sigma: " << format_number(observation_sigma) << '\n'
                  << "sigma_seconds: " << format_number(inputs.sigma) << '\n'
                  << "offset_cdf: " << format_number(inputs.offset) << '\n'
                  << "displacement_cdf: " << format_number(inputs.displacement) << "\n\n"
                  << std::left << std::setw(13) << "direction"
                  << std::setw(19) << "target_cdf"
                  << std::setw(22) << "delta_sigma" << "delta_seconds\n";
        print_result(increasing);
        print_result(decreasing);

        if (!increasing.available && !decreasing.available) {
            std::cerr << "error: neither direction has a target CDF in [0,1]\n";
            return 2;
        }
        return 0;
    } catch (const InputError& error) {
        std::cerr << "error: " << error.what() << "\nUse --help for usage.\n";
        return 2;
    } catch (const std::exception& error) {
        std::cerr << "numerical error: " << error.what() << '\n';
        return 1;
    }
}
