// SPDX-License-Identifier: Apache-2.0
// Copyright 2026 DWS Offshore Fund
// Minimal Go integration example invoking the zero-dependency EDX v0.3.0 validator CLI.
// Run from repo root: go run examples/go/validate_edx.go conformance/edx-v0.3/001_valid_minimal_v03.edx.json
package main

import (
	"fmt"
	"os"
	"os/exec"
)

func main() {
	target := "conformance/edx-v0.3/001_valid_minimal_v03.edx.json"
	if len(os.Args) > 1 {
		target = os.Args[1]
	}
	cmd := exec.Command("go", "-C", "packages/edx-go", "run", "./cmd/edx-validate", "../../"+target)
	cmd.Stdout = os.Stdout
	cmd.Stderr = os.Stderr
	if err := cmd.Run(); err != nil {
		fmt.Fprintf(os.Stderr, "EDX validation failed: %v\n", err)
		os.Exit(1)
	}
}
