// Package clients — HTTP-клиенты межсервисного взаимодействия (suite, graph).
package clients

import (
	"bytes"
	"context"
	"encoding/json"
	"errors"
	"fmt"
	"io"
	"net/http"
	"net/url"
	"strings"
	"time"

	"aieval/internal/graphops"
	"aieval/internal/suite"
)

// ErrNotFound — ресурс не найден в удалённом сервисе (404).
var ErrNotFound = errors.New("not found")

func newHTTP() *http.Client { return &http.Client{Timeout: 30 * time.Second} }

// SuiteClient — клиент к сервису каталога наборов.
type SuiteClient struct {
	BaseURL string
	HTTP    *http.Client
}

// NewSuiteClient создаёт клиент suite-сервиса.
func NewSuiteClient(baseURL string) *SuiteClient {
	return &SuiteClient{BaseURL: strings.TrimRight(baseURL, "/"), HTTP: newHTTP()}
}

// GetSuite возвращает полный набор (включая эталоны) или ErrNotFound.
func (c *SuiteClient) GetSuite(ctx context.Context, id string) (*suite.Suite, error) {
	var s suite.Suite
	if err := getJSON(ctx, c.HTTP, c.BaseURL+"/v1/suites/"+url.PathEscape(id), &s); err != nil {
		return nil, err
	}
	return &s, nil
}

// SuiteSummary — краткое описание встроенного набора (без кейсов и эталонов).
type SuiteSummary struct {
	ID        string `json:"id"`
	Version   string `json:"version"`
	Status    string `json:"status"`
	CaseCount int    `json:"case_count"`
}

// ListSuites возвращает встроенные наборы.
func (c *SuiteClient) ListSuites(ctx context.Context) ([]SuiteSummary, error) {
	var out []SuiteSummary
	if err := getJSON(ctx, c.HTTP, c.BaseURL+"/v1/suites", &out); err != nil {
		return nil, err
	}
	return out, nil
}

// GraphClient — клиент к сервису графовых операций.
type GraphClient struct {
	BaseURL string
	HTTP    *http.Client
}

// NewGraphClient создаёт клиент graph-сервиса.
func NewGraphClient(baseURL string) *GraphClient {
	return &GraphClient{BaseURL: strings.TrimRight(baseURL, "/"), HTTP: newHTTP()}
}

// RunOp выполняет операцию над графом кейса и возвращает результат в виде JSON-значения.
func (c *GraphClient) RunOp(ctx context.Context, name string, spec graphops.Spec, params graphops.Params) (any, error) {
	body := map[string]any{"graph": spec, "params": params}
	var out struct {
		Result any `json:"result"`
	}
	if err := postJSON(ctx, c.HTTP, c.BaseURL+"/v1/ops/"+url.PathEscape(name), body, &out); err != nil {
		return nil, err
	}
	return out.Result, nil
}

func getJSON(ctx context.Context, h *http.Client, u string, out any) error {
	req, err := http.NewRequestWithContext(ctx, http.MethodGet, u, nil)
	if err != nil {
		return err
	}
	return do(h, req, out)
}

func postJSON(ctx context.Context, h *http.Client, u string, body, out any) error {
	payload, err := json.Marshal(body)
	if err != nil {
		return err
	}
	req, err := http.NewRequestWithContext(ctx, http.MethodPost, u, bytes.NewReader(payload))
	if err != nil {
		return err
	}
	req.Header.Set("Content-Type", "application/json")
	return do(h, req, out)
}

func do(h *http.Client, req *http.Request, out any) error {
	resp, err := h.Do(req)
	if err != nil {
		return fmt.Errorf("%s %s: %w", req.Method, req.URL.Path, err)
	}
	defer resp.Body.Close()
	data, _ := io.ReadAll(resp.Body)
	switch {
	case resp.StatusCode == http.StatusNotFound:
		return ErrNotFound
	case resp.StatusCode >= 300:
		return fmt.Errorf("%s %s: status %d: %s", req.Method, req.URL.Path, resp.StatusCode, strings.TrimSpace(string(data)))
	}
	return json.Unmarshal(data, out)
}
