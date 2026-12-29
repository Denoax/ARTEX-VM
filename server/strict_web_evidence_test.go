package server

import "testing"

func TestCreateTaskPersistsStrictWebEvidence(t *testing.T) {
	g := newGateServer(t)
	for _, tc := range []struct {
		fields string
		want   bool
	}{
		{"", false},
		{`,"strict_web_evidence":true`, true},
	} {
		code, body := g.do(t, "POST", "/api/tasks", `{"description":"strict create","goal":"`+gateTestGoal+`"`+tc.fields+`}`)
		id, _ := body["id"].(string)
		if code != 201 || id == "" {
			t.Fatalf("create %q: %d %v", tc.fields, code, body)
		}
		g.cleanupTask(t, id)
		task, _ := g.m.Task(id)
		opts, err := task.Store.LaunchOptions(t.Context())
		if err != nil || opts.StrictWebEvidence != tc.want {
			t.Fatalf("strict mode %q = %v, %v; want %v", tc.fields, opts.StrictWebEvidence, err, tc.want)
		}
	}
}
