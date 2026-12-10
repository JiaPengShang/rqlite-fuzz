// Coverage snapshot hook used only by the rqlite-fuzz harness.
// It is compiled into the coverage-instrumented rqlited binary and does not
// change any database behaviour: on SIGUSR1 it writes the current coverage
// meta-data and counters to $GOCOVERDIR/snap-<n>, so the fuzzer can measure
// coverage of a running cluster without restarting it.
package main

import (
	"fmt"
	"os"
	"os/signal"
	"path/filepath"
	"runtime/coverage"
	"syscall"
)

func init() {
	base := os.Getenv("GOCOVERDIR")
	if base == "" {
		return
	}
	ch := make(chan os.Signal, 1)
	signal.Notify(ch, syscall.SIGUSR1)
	go func() {
		n := 0
		for range ch {
			n++
			dir := filepath.Join(base, fmt.Sprintf("snap-%06d", n))
			if err := os.MkdirAll(dir, 0o755); err != nil {
				continue
			}
			_ = coverage.WriteMetaDir(dir)
			_ = coverage.WriteCountersDir(dir)
			_ = os.WriteFile(filepath.Join(base, "latest"), []byte(dir), 0o644)
		}
	}()
}
