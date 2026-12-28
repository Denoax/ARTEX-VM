package server

import (
	"context"
	"encoding/hex"
	"encoding/json"
	"errors"
	"fmt"
	"io"
	"net"
	"time"
)

// pamCheck talks only to the guest-local root-owned PAM helper. The helper
// authenticates one configured Linux admin account and reports a keyed,
// ephemeral fingerprint of that account's UID and shadow password hash.
// A changed password, account lock, group removal, or helper restart ends
// existing ARTEX sessions for that account.
func (s *Server) pamCheck(ctx context.Context, op, password string) (fingerprint string, ok bool, err error) {
	if s.pamAdminUser == "" || s.pamSocket == "" {
		return "", false, errors.New("PAM bridge is not configured")
	}
	if op != "login" && op != "status" {
		return "", false, errors.New("unsupported PAM bridge operation")
	}
	ctx, cancel := context.WithTimeout(ctx, 3*time.Second)
	defer cancel()
	conn, err := (&net.Dialer{}).DialContext(ctx, "unix", s.pamSocket)
	if err != nil {
		return "", false, fmt.Errorf("connect to PAM bridge: %w", err)
	}
	defer conn.Close()
	if err := conn.SetDeadline(time.Now().Add(3 * time.Second)); err != nil {
		return "", false, err
	}
	if err := json.NewEncoder(conn).Encode(struct {
		Op       string `json:"op"`
		Username string `json:"username"`
		Password string `json:"password,omitempty"`
	}{op, s.pamAdminUser, password}); err != nil {
		return "", false, fmt.Errorf("send PAM request: %w", err)
	}
	var resp struct {
		OK          bool   `json:"ok"`
		Fingerprint string `json:"fingerprint"`
		Error       string `json:"error"`
	}
	if err := json.NewDecoder(io.LimitReader(conn, 4096)).Decode(&resp); err != nil {
		return "", false, fmt.Errorf("read PAM response: %w", err)
	}
	if resp.Error != "" {
		return "", false, errors.New("PAM bridge unavailable")
	}
	if !resp.OK {
		return "", false, nil
	}
	b, err := hex.DecodeString(resp.Fingerprint)
	if err != nil || len(b) != 32 {
		return "", false, errors.New("PAM bridge returned an invalid fingerprint")
	}
	return resp.Fingerprint, true, nil
}

func (s *Server) pamEnabled() bool {
	return s.pamAdminUser != "" && s.pamSocket != ""
}
