#include <iostream>

#include "{{package}}/core.hpp"

int main() {
  std::cout << {{package}}::version_text() << '\n';
  return 0;
}
