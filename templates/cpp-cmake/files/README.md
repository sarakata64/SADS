# {{name}}

{{description}}

```sh
cmake -S . -B build
cmake --build build --config Debug
ctest --test-dir build -C Debug --output-on-failure
```

This project is built with SADS: its configuration is in `.sads/project.yaml`.
