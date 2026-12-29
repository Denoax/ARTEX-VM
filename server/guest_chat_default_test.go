package server

import (
	"testing"

	"github.com/Autumn-27/artex/db"
)

func TestGuestDefaultChatAgentRequiresEnabledGuestCodingAgent(t *testing.T) {
	t.Setenv("ARTEX_GUEST_FULL_VM_TOOLS", "1")
	t.Setenv("ARTEX_SANDBOX", "off")
	t.Setenv("ARTEX_ALLOW_UNISOLATED", "1")
	t.Setenv("ARTEX_DEFAULT_CHAT_AGENT", "study_coder")
	ags := []*db.Agent{{Key: "study_coder", Enabled: true}}
	if got := (&Server{}).guestDefaultChatAgent(ags); got != "study_coder" {
		t.Fatalf("enabled guest coding agent was not selected: %q", got)
	}
	ags[0].Enabled = false
	if got := (&Server{}).guestDefaultChatAgent(ags); got != "" {
		t.Fatalf("disabled guest coding agent was selected: %q", got)
	}
	ags[0].Enabled = true
	t.Setenv("ARTEX_DEFAULT_CHAT_AGENT", "../../host")
	if got := (&Server{}).guestDefaultChatAgent(ags); got != "" {
		t.Fatalf("invalid agent key was selected: %q", got)
	}
	t.Setenv("ARTEX_DEFAULT_CHAT_AGENT", "study_coder")
	if got := (&Server{controllerOnly: true}).guestDefaultChatAgent(ags); got != "" {
		t.Fatalf("host controller selected a guest agent: %q", got)
	}
	t.Setenv("ARTEX_GUEST_FULL_VM_TOOLS", "")
	if got := (&Server{}).guestDefaultChatAgent(ags); got != "" {
		t.Fatalf("ordinary host selected a guest agent: %q", got)
	}
}
