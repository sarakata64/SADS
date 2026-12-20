cmake_minimum_required(VERSION 3.20)
project({{package}} VERSION 0.1.0 LANGUAGES CXX)

set(CMAKE_CXX_STANDARD 17)
set(CMAKE_CXX_STANDARD_REQUIRED ON)
set(CMAKE_CXX_EXTENSIONS OFF)

# Warnings are errors: the build gate doubles as the linter.
if(MSVC)
  add_compile_options(/W4 /WX /permissive- /utf-8)
else()
  add_compile_options(-Wall -Wextra -Wpedantic -Werror)
endif()

# The logic lives in a library with no user-interface code, so that it can be tested.
add_library({{package}}_core
  src/core.cpp
)
target_include_directories({{package}}_core PUBLIC include)

add_executable({{package}} src/main.cpp)
target_link_libraries({{package}} PRIVATE {{package}}_core)

enable_testing()
add_executable({{package}}_tests tests/test_main.cpp)
target_link_libraries({{package}}_tests PRIVATE {{package}}_core)
add_test(NAME {{package}}_tests COMMAND {{package}}_tests)
