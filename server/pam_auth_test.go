package server

import (
	"context"
	"encoding/json"
	"errors"
	"net"
	"net/http"
	"net/http/httptest"
	"path/filepath"
	"strings"
	"sync"
	"testing"
	"time"

	"github.com/Autumn-27/artex/db"
)

type pamTestSessions struct{ *memSessions }

func (m *pamTestSessions) CreateUser(n db.NewUser) (*db.User, error) {
	m.mu.Lock()
	defer m.mu.Unlock()
	key := strings.ToLower(n.Username)
	if _, exists := m.users[key]; exists {
		return nil, db.ErrUsernameTaken
	}
	u := &db.User{ID: int64(len(m.users) + 1), Username: n.Username, Source: n.Source}
	m.users[key] = u
	return u, nil
}

type pamTestBridge struct {
	mu          sync.Mutex
	fingerprint string
	valid       bool
	password    string
}

func newPAMTestBridge(t *testing.T) (string, *pamTestBridge) {
	t.Helper()
	path := filepath.Join(t.TempDir(), "auth.sock")
	listener, err := net.Listen("unix", path)
	if err != nil {
		t.Fatal(err)
	}
	t.Cleanup(func() { _ = listener.Close() })
	bridge := &pamTestBridge{fingerprint: strings.Repeat("a", 64), valid: true, password: "guest-password-1"}
	go func() {
		for {
			conn, err := listener.Accept()
			if err != nil {
				return
			}
			go func() {
				defer conn.Close()
				var request struct {
					Op       string `json:"op"`
					Username string `json:"username"`
					Password string `json:"password"`
				}
				if json.NewDecoder(conn).Decode(&request) != nil {
					return
				}
				bridge.mu.Lock()
				valid, fingerprint, password := bridge.valid, bridge.fingerprint, bridge.password
				bridge.mu.Unlock()
				valid = valid && request.Username == "labadmin" &&
					(request.Op == "status" && request.Password == "" || request.Op == "login" && request.Password == password)
				_ = json.NewEncoder(conn).Encode(map[string]any{"ok": valid, "fingerprint": fingerprint})
			}()
		}
	}()
	return path, bridge
}

func newPAMTestServer(path string) (*Server, *pamTestSessions) {
	store := &pamTestSessions{newMemSessions()}
	s := &Server{
		jwtKey:     []byte("0123456789abcdef0123456789abcdef"),
		loginLimit: newLoginLimiter(time.Now), sessions: store,
		pamAdminUser: "labadmin", pamSocket: path,
	}
	return s, store
}

func TestPAMLoginBindsGuestAccountAndSession(t *testing.T) {
	path, _ := newPAMTestBridge(t)
	s, store := newPAMTestServer(path)
	if got := loginAs(s, "labadmin", "wrong-password"); got.Code != 401 {
		t.Fatalf("wrong guest password: status=%d, want 401", got.Code)
	}
	if u, _ := store.GetUserByUsername("labadmin"); u != nil {
		t.Fatal("wrong password provisioned a user")
	}
	w := loginAs(s, "labadmin", "guest-password-1")
	if w.Code != 200 {
		t.Fatalf("guest login: status=%d body=%s", w.Code, w.Body.String())
	}
	u, err := store.GetUserByUsername("labadmin")
	if err != nil || u == nil || u.Source != db.UserSourcePAM || u.PasswordHash != "" {
		t.Fatalf("provisioned user = %+v, %v", u, err)
	}
	principal, err := s.principalForToken(context.Background(), tokenOf(t, w))
	if err != nil || principal.Username != "labadmin" || principal.Method != AuthPAM || principal.UserID != u.ID {
		t.Fatalf("PAM session principal = %+v, %v", principal, err)
	}
	if got := loginAs(s, "LABADMIN", "guest-password-1"); got.Code != 401 {
		t.Fatalf("wrong case guest name: status=%d, want 401", got.Code)
	}
}

func TestPAMSessionEndsWhenOSCredentialChanges(t *testing.T) {
	path, bridge := newPAMTestBridge(t)
	s, store := newPAMTestServer(path)
	w := loginAs(s, "labadmin", "guest-password-1")
	if w.Code != 200 {
		t.Fatalf("guest login: status=%d body=%s", w.Code, w.Body.String())
	}
	token := tokenOf(t, w)
	claims, ok := parseSessionJWT(token, s.jwtKey)
	if !ok || claims.PAMFingerprint == "" {
		t.Fatal("PAM token has no credential fingerprint")
	}
	bridge.mu.Lock()
	bridge.fingerprint = strings.Repeat("b", 64)
	bridge.mu.Unlock()
	if _, err := s.principalForToken(context.Background(), token); !errors.Is(err, errInvalidSession) {
		t.Fatalf("changed OS credential: error=%v, want invalid session", err)
	}
	row, err := store.GetSession(context.Background(), claims.ID)
	if err != nil || row == nil || row.RevokedAt == nil {
		t.Fatalf("changed OS credential did not revoke session: row=%+v err=%v", row, err)
	}
}

func TestPAMSessionEndsWhenOSAccountIsDisabled(t *testing.T) {
	path, bridge := newPAMTestBridge(t)
	s, store := newPAMTestServer(path)
	w := loginAs(s, "labadmin", "guest-password-1")
	if w.Code != 200 {
		t.Fatalf("guest login: status=%d", w.Code)
	}
	token := tokenOf(t, w)
	claims, _ := parseSessionJWT(token, s.jwtKey)
	bridge.mu.Lock()
	bridge.valid = false
	bridge.mu.Unlock()
	if _, err := s.principalForToken(context.Background(), token); !errors.Is(err, errInvalidSession) {
		t.Fatalf("disabled guest account: error=%v, want invalid session", err)
	}
	row, err := store.GetSession(context.Background(), claims.ID)
	if err != nil || row == nil || row.RevokedAt == nil {
		t.Fatalf("disabled guest account did not revoke session: row=%+v err=%v", row, err)
	}
}

func TestPAMBridgeOutageFailsClosed(t *testing.T) {
	path, _ := newPAMTestBridge(t)
	s, _ := newPAMTestServer(path)
	w := loginAs(s, "labadmin", "guest-password-1")
	if w.Code != 200 {
		t.Fatalf("guest login: status=%d", w.Code)
	}
	token := tokenOf(t, w)
	s.pamSocket = filepath.Join(t.TempDir(), "missing.sock")
	if _, err := s.principalForToken(context.Background(), token); err == nil || errors.Is(err, errInvalidSession) {
		t.Fatalf("bridge outage: error=%v, want unavailable", err)
	}
	if got := loginAs(s, "labadmin", "guest-password-1"); got.Code != 503 {
		t.Fatalf("bridge outage login: status=%d, want 503", got.Code)
	}
}

func TestPAMModeRejectsLocalAccounts(t *testing.T) {
	path, _ := newPAMTestBridge(t)
	s, store := newPAMTestServer(path)
	store.addUser(t, "Alice", "local-password-1")
	w := loginAs(s, "Alice", "local-password-1")
	if w.Code != 401 {
		t.Fatalf("local login in guest mode: status=%d, want 401", w.Code)
	}
	u, err := store.GetUserByUsername("Alice")
	if err != nil || u == nil {
		t.Fatalf("local user lookup: %v", err)
	}
	token, err := s.issueSession(httptest.NewRequest(http.MethodPost, "/api/auth/login", nil), u, 0)
	if err != nil {
		t.Fatalf("issue old local token: %v", err)
	}
	if _, err := s.principalForToken(context.Background(), token); !errors.Is(err, errInvalidSession) {
		t.Fatalf("old local token in guest mode: %v, want invalid session", err)
	}
}

func TestPAMModeDisablesLocalPasswordSetup(t *testing.T) {
	path, _ := newPAMTestBridge(t)
	s, _ := newPAMTestServer(path)
	w := httptest.NewRecorder()
	s.authInit(w, httptest.NewRequest(http.MethodPost, "/api/auth/init", strings.NewReader(`{"password":"local-password-1"}`)))
	if w.Code != 403 {
		t.Fatalf("local password setup in guest mode: status=%d, want 403", w.Code)
	}
}
