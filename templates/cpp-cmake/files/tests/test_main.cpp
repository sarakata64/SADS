// A dependency-free test runner: each TEST registers a function; CHECK records failures.
// ctest runs this program; a non-zero exit code fails the "test" gate.
#include <functional>
#include <iostream>
#include <string>
#include <utility>
#include <vector>

#include "{{package}}/core.hpp"

namespace {

std::vector<std::pair<std::string, std::function<void()>>>& registry() {
  static std::vector<std::pair<std::string, std::function<void()>>> tests;
  return tests;
}
int failures = 0;

struct Register {
  Register(const char* name, std::function<void()> fn) { registry().emplace_back(name, std::move(fn)); }
};

}  // namespace

#define TEST(name)                                  \
  static void name();                               \
  static const Register register_##name(#name, name); \
  static void name()

#define CHECK(expr)                                                                  \
  do {                                                                               \
    if (!(expr)) {                                                                   \
      ++failures;                                                                    \
      std::cerr << __FILE__ << ':' << __LINE__ << ": CHECK failed: " #expr << '\n'; \
    }                                                                                \
  } while (false)

TEST(version_names_the_program) {
  CHECK({{package}}::version_text().find("{{name}}") == 0);
}

int main() {
  for (const auto& [name, fn] : registry()) {
    const int before = failures;
    fn();
    std::cout << (failures == before ? "ok   " : "FAIL ") << name << '\n';
  }
  std::cout << registry().size() << " tests, " << failures << " failed checks\n";
  return failures == 0 ? 0 : 1;
}
