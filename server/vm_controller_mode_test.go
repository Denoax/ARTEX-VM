package server

import (
	"net/http"
	"net/http/httptest"
	"strings"
	"testing"
	"time"
)

func TestVMControllerRoutesHaveNoAgentOrFileAPI(t *testing.T) {
	t.Setenv("ARTEX_VM_CONTROL_SOCKET", "")
	s := &Server{controllerOnly: true, jwtKey: []byte("0123456789abcdef0123456789abcdef"), loginLimit: newLoginLimiter(time.Now)}
	store := newMemSessions()
	store.addUser(t, "ARTEX", "local-password-1")
	s.sessions = store
	login := loginAs(s, "ARTEX", "local-password-1")
	if login.Code != http.StatusOK {
		t.Fatalf("host login: status=%d", login.Code)
	}
	token := tokenOf(t, login)

	for _, tc := range []struct {
		method, path string
		want         int
	}{
		{http.MethodGet, "/api/vm/workspace", http.StatusOK},
		{http.MethodPost, "/api/vm/workspace/power", http.StatusNotFound},
		{http.MethodGet, "/api/vm/study-lab", http.StatusNotFound},
		{http.MethodGet, "/api/tasks", http.StatusNotFound},
		{http.MethodPost, "/api/tasks", http.StatusNotFound},
		{http.MethodPost, "/api/chat", http.StatusNotFound},
		{http.MethodPost, "/api/workspace/write", http.StatusNotFound},
		{http.MethodPost, "/api/commands", http.StatusNotFound},
		{http.MethodPost, "/api/llm", http.StatusNotFound},
	} {
		t.Run(tc.method+" "+tc.path, func(t *testing.T) {
			body := strings.NewReader(`{"action":"invalid"}`)
			req := httptest.NewRequest(tc.method, tc.path, body)
			req.Header.Set("Authorization", "Bearer "+token)
			w := httptest.NewRecorder()
			s.Handler().ServeHTTP(w, req)
			if w.Code != tc.want {
				t.Fatalf("status=%d, want %d, body=%s", w.Code, tc.want, w.Body.String())
			}
		})
	}
}

func TestVMWorkspacePowerRequiresHostAdministrator(t *testing.T) {
	t.Setenv("ARTEX_VM_CONTROL_SOCKET", "/nonexistent/control.sock")
	s := &Server{controllerOnly: true, jwtKey: []byte("0123456789abcdef0123456789abcdef"), loginLimit: newLoginLimiter(time.Now)}
	store := newMemSessions()
	store.addUser(t, "viewer", "local-password-2")
	s.sessions = store
	login := loginAs(s, "viewer", "local-password-2")
	if login.Code != http.StatusOK {
		t.Fatalf("viewer login: status=%d", login.Code)
	}
	req := httptest.NewRequest(http.MethodPost, "/api/vm/workspace/power", strings.NewReader(`{"action":"start"}`))
	req.Header.Set("Authorization", "Bearer "+tokenOf(t, login))
	w := httptest.NewRecorder()
	s.Handler().ServeHTTP(w, req)
	if w.Code != http.StatusForbidden {
		t.Fatalf("power status=%d, want 403", w.Code)
	}
}

func TestVMWorkspaceGuestURL(t *testing.T) {
	for _, tc := range []struct{ raw, want string }{
		{"http://localhost:18787", "http://localhost:18787"},
		{"https://guest.example.test/artex", "https://guest.example.test/artex"},
		{"javascript:alert(1)", ""},
		{"http://user:password@localhost:18787", ""},
		{"http://localhost:18787/#fragment", ""},
		{"/relative", ""},
	} {
		t.Setenv("ARTEX_VM_GUEST_URL", tc.raw)
		if got := vmWorkspaceGuestURL(); got != tc.want {
			t.Errorf("url %q: got %q, want %q", tc.raw, got, tc.want)
		}
	}
}
