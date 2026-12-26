package main

import (
	"bytes"
	"context"
	"crypto/sha256"
	"encoding/hex"
	"fmt"
	"io"
	"os"
	"os/exec"
)

func fileSHA256(path string) (string, error) {
	f, err := os.Open(path)
	if err != nil {
		return "", fmt.Errorf("open %s for sha256: %w", path, err)
	}
	defer f.Close()

	h := sha256.New()
	if _, err := io.Copy(h, f); err != nil {
		return "", fmt.Errorf("hash %s: %w", path, err)
	}
	return hex.EncodeToString(h.Sum(nil)), nil
}

func pushSnapshotSSH(ctx context.Context, dbPath string, sha string, targetHost string, keyPath string) error {
	f, err := os.Open(dbPath)
	if err != nil {
		return fmt.Errorf("open snapshot for ssh push: %w", err)
	}
	defer f.Close()

	args := []string{
		"-o", "BatchMode=yes",
		"-o", "StrictHostKeyChecking=no",
		"-o", "UserKnownHostsFile=/dev/null",
		"-o", "ConnectTimeout=10",
		"-i", keyPath,
		targetHost,
		sha,
	}
	cmd := exec.CommandContext(ctx, "ssh", args...)
	cmd.Stdin = f
	var stdout, stderr bytes.Buffer
	cmd.Stdout = &stdout
	cmd.Stderr = &stderr

	if err := cmd.Run(); err != nil {
		return fmt.Errorf("ssh push failed: %w (stdout=%q stderr=%q)", err, stdout.String(), stderr.String())
	}
	if stdout.Len() > 0 {
		fmt.Print(stdout.String())
	}
	return nil
}
