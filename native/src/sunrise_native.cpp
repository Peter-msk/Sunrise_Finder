#include <pybind11/pybind11.h>
#include <pybind11/stl.h>

#include <algorithm>
#include <array>
#include <cmath>
#include <cstdint>
#include <filesystem>
#include <fstream>
#include <iomanip>
#include <limits>
#include <sstream>
#include <stdexcept>
#include <string>
#include <tuple>
#include <utility>
#include <vector>

namespace py = pybind11;
namespace fs = std::filesystem;

namespace {
constexpr std::uint64_t FNV_OFFSET = 14695981039346656037ULL;
constexpr std::uint64_t FNV_PRIME = 1099511628211ULL;
constexpr std::size_t SAMPLE_BYTES = 64 * 1024;
constexpr double EARTH_RADIUS_M = 6371008.8;
constexpr double PI = 3.141592653589793238462643383279502884;

void fnv_update(std::uint64_t& hash, const char* data, std::size_t size) {
    for (std::size_t i = 0; i < size; ++i) {
        hash ^= static_cast<unsigned char>(data[i]);
        hash *= FNV_PRIME;
    }
}

void fnv_update_u64(std::uint64_t& hash, std::uint64_t value) {
    std::array<char, sizeof(value)> bytes{};
    for (std::size_t i = 0; i < sizeof(value); ++i) {
        bytes[i] = static_cast<char>((value >> (i * 8)) & 0xFFU);
    }
    fnv_update(hash, bytes.data(), bytes.size());
}

std::string fast_file_fingerprint(const std::string& path_utf8) {
    const fs::path path = fs::u8path(path_utf8);
    std::error_code ec;
    if (!fs::is_regular_file(path, ec) || ec) {
        throw std::runtime_error("file not found or not a regular file");
    }
    const std::uint64_t file_size = static_cast<std::uint64_t>(fs::file_size(path, ec));
    if (ec) {
        throw std::runtime_error("unable to determine file size");
    }

    std::ifstream input(path, std::ios::binary);
    if (!input) {
        throw std::runtime_error("unable to open file");
    }

    std::uint64_t hash = FNV_OFFSET;
    fnv_update_u64(hash, file_size);

    std::vector<char> buffer(SAMPLE_BYTES);
    const auto read_sample = [&](std::uint64_t offset) {
        if (file_size == 0) {
            return;
        }
        input.clear();
        input.seekg(static_cast<std::streamoff>(offset), std::ios::beg);
        if (!input) {
            throw std::runtime_error("unable to seek file");
        }
        input.read(buffer.data(), static_cast<std::streamsize>(buffer.size()));
        const std::streamsize count = input.gcount();
        if (count > 0) {
            fnv_update(hash, buffer.data(), static_cast<std::size_t>(count));
        }
    };

    read_sample(0);
    if (file_size > SAMPLE_BYTES * 2ULL) {
        const std::uint64_t middle = file_size / 2ULL;
        read_sample(middle > SAMPLE_BYTES / 2ULL ? middle - SAMPLE_BYTES / 2ULL : 0ULL);
    }
    if (file_size > SAMPLE_BYTES) {
        read_sample(file_size - SAMPLE_BYTES);
    }

    std::ostringstream out;
    out << std::hex << std::setfill('0') << std::setw(16) << hash;
    return out.str();
}

double deg_to_rad(double value) {
    return value * PI / 180.0;
}

double haversine_m(double lat1, double lon1, double lat2, double lon2) {
    const double p1 = deg_to_rad(lat1);
    const double p2 = deg_to_rad(lat2);
    const double dlat = deg_to_rad(lat2 - lat1);
    const double dlon = deg_to_rad(lon2 - lon1);
    const double s1 = std::sin(dlat / 2.0);
    const double s2 = std::sin(dlon / 2.0);
    const double a = s1 * s1 + std::cos(p1) * std::cos(p2) * s2 * s2;
    const double bounded = std::min(1.0, std::max(0.0, a));
    return 2.0 * EARTH_RADIUS_M * std::asin(std::sqrt(bounded));
}

std::vector<std::tuple<int, double>> batch_nearest_points(
    const std::vector<std::pair<double, double>>& photo_lat_lon,
    const std::vector<std::pair<double, double>>& point_lat_lon,
    double max_distance_m
) {
    std::vector<std::tuple<int, double>> result;
    result.reserve(photo_lat_lon.size());
    for (const auto& photo : photo_lat_lon) {
        int best_index = -1;
        double best_distance = std::numeric_limits<double>::infinity();
        for (std::size_t i = 0; i < point_lat_lon.size(); ++i) {
            const auto& point = point_lat_lon[i];
            const double distance = haversine_m(photo.first, photo.second, point.first, point.second);
            if (distance < best_distance) {
                best_distance = distance;
                best_index = static_cast<int>(i);
            }
        }
        if (best_index < 0 || (max_distance_m >= 0.0 && best_distance > max_distance_m)) {
            result.emplace_back(-1, best_distance);
        } else {
            result.emplace_back(best_index, best_distance);
        }
    }
    return result;
}
}  // namespace

PYBIND11_MODULE(sunrise_native, module) {
    module.doc() = "Sunrise Finder optional native acceleration helpers";
    module.def("fast_file_fingerprint", &fast_file_fingerprint, py::arg("path"),
               "Return a stable quick content fingerprint using sampled file blocks.");
    module.def("haversine_m", &haversine_m,
               py::arg("lat1"), py::arg("lon1"), py::arg("lat2"), py::arg("lon2"));
    module.def("batch_nearest_points", &batch_nearest_points,
               py::arg("photo_lat_lon"), py::arg("point_lat_lon"), py::arg("max_distance_m") = -1.0,
               "Find the nearest survey-point index and distance for each photo coordinate.");
}
