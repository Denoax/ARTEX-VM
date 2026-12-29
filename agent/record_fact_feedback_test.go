package agent

import (
	"encoding/json"
	"strings"
	"testing"

	"github.com/Autumn-27/artex/db"
)

func TestRecordFactBatchShowsUnverifiedProvenance(t *testing.T) {
	d := testDB(t)
	t.Cleanup(func() { _ = d.Close() })
	task, err := d.CreateTaskWithOptions("fact-feedback-test", "record a fact", db.TaskCreateOptions{})
	if err != nil {
		t.Fatal(err)
	}
	t.Cleanup(func() { _ = d.DeleteTask(task.ID) })
	store := d.Exploration(task.ExplorationID)
	intent, err := store.AddIntent(map[string]any{"summary": "inspect a lab route"}, 8, nil, "planner")
	if err != nil {
		t.Fatal(err)
	}
	ts := NewToolSet(store, "work#1")
	ts.SetOwnerNode(intent)
	ts.SetTaskID(task.ID)
	res, err := ts.recordFact().Call(t.Context(), json.RawMessage(`{"facts":[{"summary":"A lab route returned 200","source":"tool_output","confidence":"observed","evidence":"fabricated status line from no tool result"}]}`), nil)
	if err != nil || res.IsError {
		t.Fatalf("record_fact = (%s, %v)", res.Flatten(), err)
	}
	var out struct {
		Verification map[string]struct {
			Provenance     string `json:"provenance"`
			ProvenanceNote string `json:"provenance_note"`
		} `json:"verification"`
	}
	if err := json.Unmarshal([]byte(res.Flatten()), &out); err != nil {
		t.Fatal(err)
	}
	if got := out.Verification["0"]; got.Provenance != factProvenanceUnverified || !strings.Contains(got.ProvenanceNote, "tool_result") {
		t.Fatalf("unverified fact feedback = %+v", got)
	}
}

func TestRecordFactBatchAllErrorsSaysNothingRecorded(t *testing.T) {
	res, err := formatRecordFactResult(true, []int64{0}, map[string]string{"0": "invalid fact"}, nil, 0)
	if err != nil || !res.IsError {
		t.Fatalf("all-error result = (%s, %v)", res.Flatten(), err)
	}
	var out struct {
		Recorded bool              `json:"recorded"`
		Saved    int               `json:"saved_count"`
		Status   string            `json:"status"`
		Errors   map[string]string `json:"errors"`
	}
	if err := json.Unmarshal([]byte(res.Flatten()), &out); err != nil {
		t.Fatal(err)
	}
	if out.Recorded || out.Saved != 0 || out.Status != "NO_FACTS_RECORDED" || out.Errors["0"] == "" {
		t.Fatalf("misleading all-error result: %+v", out)
	}
}
