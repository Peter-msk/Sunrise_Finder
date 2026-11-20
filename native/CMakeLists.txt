cmake_minimum_required(VERSION 3.18)
project(SunriseFinderNative LANGUAGES CXX)

find_package(Python COMPONENTS Interpreter Development.Module REQUIRED)
find_package(pybind11 CONFIG REQUIRED)

pybind11_add_module(sunrise_native src/sunrise_native.cpp)
target_compile_features(sunrise_native PRIVATE cxx_std_17)
if(MSVC)
  target_compile_options(sunrise_native PRIVATE /O2 /EHsc /utf-8)
else()
  target_compile_options(sunrise_native PRIVATE -O3 -Wall -Wextra -Wpedantic)
endif()
set_target_properties(sunrise_native PROPERTIES
  LIBRARY_OUTPUT_DIRECTORY "${CMAKE_BINARY_DIR}/out"
  RUNTIME_OUTPUT_DIRECTORY "${CMAKE_BINARY_DIR}/out"
)
