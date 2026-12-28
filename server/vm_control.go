package server

import (
	"bytes"
	"context"
	"encoding/json"
	"fmt"
	"io"
	"net"
	"net/http"
	"net/url"
	"os"
	"strings"
	"time"
)

// vmWorkspaceStatus is returned by the configured fixed-domain host helper.
// No domain name, URI, or command is accepted from an HTTP client.
type vmWorkspaceStatus struct {
	Enabled  bool   `json:"enabled"`
	Name     string `json:"name,omitempty"`
	State    string `json:"state,omitempty"`
	Running  bool   `json:"running"`
	GuestURL string `json:"guest_url,omitempty"`
}

// vmWorkspaceGuestURL accepts only browser-safe absolute HTTP(S) URLs from
// operator configuration. An unset or invalid value simply hides the link.
func vmWorkspaceGuestURL() string {
	raw := strings.TrimSpace(os.Getenv("ARTEX_VM_GUEST_URL"))
	if raw == "" {
		return ""
	}
	u, err := url.Parse(raw)
	if err != nil || (u.Scheme != "http" && u.Scheme != "https") || u.Host == "" || u.User != nil || u.Fragment != "" || u.Opaque != "" {
		return ""
	}
	return u.String()
}

func vmWorkspaceHelper(ctx context.Context, method, path string, body []byte) (vmWorkspaceStatus, error) {
	var status vmWorkspaceStatus
	socketPath := os.Getenv("ARTEX_VM_CONTROL_SOCKET")
	if socketPath == "" {
		return status, fmt.Errorf("VM control is not configured")
	}
	transport := &http.Transport{DialContext: func(ctx context.Context, _, _ string) (net.Conn, error) {
		return (&net.Dialer{}).DialContext(ctx, "unix", socketPath)
	}}
	defer transport.CloseIdleConnections()
	client := &http.Client{Transport: transport, Timeout: 20 * time.Second}
	req, err := http.NewRequestWithContext(ctx, method, "http://artex-vm-control"+path, bytes.NewReader(body))
	if err != nil {
		return status, err
	}
	if body != nil {
		req.Header.Set("Content-Type", "application/json")
	}
	resp, err := client.Do(req)
	if err != nil {
		return status, err
	}
	defer resp.Body.Close()
	if resp.StatusCode != http.StatusOK {
		return status, fmt.Errorf("VM helper returned HTTP %d", resp.StatusCode)
	}
	if err := json.NewDecoder(io.LimitReader(resp.Body, 4096)).Decode(&status); err != nil {
		return status, err
	}
	status.Enabled = true
	status.GuestURL = vmWorkspaceGuestURL()
	return status, nil
}

func (s *Server) vmWorkspaceStatus(w http.ResponseWriter, r *http.Request) {
	w.Header().Set("Cache-Control", "no-store")
	if os.Getenv("ARTEX_VM_CONTROL_SOCKET") == "" {
		writeJSON(w, http.StatusOK, vmWorkspaceStatus{})
		return
	}
	status, err := vmWorkspaceHelper(r.Context(), http.MethodGet, "/status", nil)
	if err != nil {
		writeErr(w, http.StatusServiceUnavailable, "VM workspace control is unavailable")
		return
	}
	writeJSON(w, http.StatusOK, status)
}

func (s *Server) vmWorkspacePower(w http.ResponseWriter, r *http.Request) {
	w.Header().Set("Cache-Control", "no-store")
	principal, ok := requestPrincipal(r)
	if !ok || principal.Username != "ARTEX" || principal.Method == AuthPAM {
		writeErr(w, http.StatusForbidden, "VM power control requires the host administrator")
		return
	}
	if os.Getenv("ARTEX_VM_CONTROL_SOCKET") == "" {
		writeErr(w, http.StatusNotFound, "VM workspace control is not configured")
		return
	}
	var payload struct {
		Action string `json:"action"`
	}
	decoder := json.NewDecoder(io.LimitReader(r.Body, 129))
	decoder.DisallowUnknownFields()
	if err := decoder.Decode(&payload); err != nil {
		writeErr(w, http.StatusBadRequest, "Invalid power request")
		return
	}
	switch payload.Action {
	case "start", "shutdown", "force_off":
	default:
		writeErr(w, http.StatusBadRequest, "Unsupported power action")
		return
	}
	body, _ := json.Marshal(payload)
	status, err := vmWorkspaceHelper(r.Context(), http.MethodPost, "/power", body)
	if err != nil {
		writeErr(w, http.StatusServiceUnavailable, "VM workspace power action failed")
		return
	}
	writeJSON(w, http.StatusOK, status)
}
