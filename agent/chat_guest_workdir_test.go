package agent

import (
	"strings"
	"testing"
)

func TestChatWorkDirSpecGuestFullVMFlag(t *testing.T) {
	t.Setenv("ARTEX_GUEST_FULL_VM_TOOLS", "")
	defaultSpec := chatWorkDirSpec("/work/sessions/conv-1")
	if !strings.Contains(defaultSpec, "do not write to /tmp or other absolute paths") {
		t.Fatalf("default file output rule changed: %q", defaultSpec)
	}

	t.Setenv("ARTEX_GUEST_FULL_VM_TOOLS", "1")
	guestSpec := chatWorkDirSpec("/work/sessions/conv-1")
	for _, want := range []string{
		"/work/sessions/conv-1",
		"file tools are confined to this directory",
		"absolute guest path",
	} {
		if !strings.Contains(guestSpec, want) {
			t.Fatalf("guest workdir notice missing %q: %q", want, guestSpec)
		}
	}
	if strings.Contains(guestSpec, "do not write to /tmp or other absolute paths") {
		t.Fatalf("guest workdir notice retained the default path ban: %q", guestSpec)
	}
}
