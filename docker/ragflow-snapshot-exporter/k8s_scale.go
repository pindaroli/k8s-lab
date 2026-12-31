package main

import (
	"bytes"
	"context"
	"crypto/tls"
	"crypto/x509"
	"encoding/json"
	"fmt"
	"io"
	"log"
	"net/http"
	"net/url"
	"os"
	"strings"
	"time"
)

const (
	serviceAccountTokenPath = "/var/run/secrets/kubernetes.io/serviceaccount/token"
	serviceAccountCAPath    = "/var/run/secrets/kubernetes.io/serviceaccount/ca.crt"
	serviceAccountNSPath    = "/var/run/secrets/kubernetes.io/serviceaccount/namespace"
	defaultRagflowNamespace = "ragflow-system"
)

type StackState struct {
	Replicas      int
	ReadyReplicas int
	PodLastStart  time.Time
	HasPod        bool
}

type K8sAPI interface {
	GetStackState(ctx context.Context) (*StackState, error)
	ShutdownStackOrdered(ctx context.Context, cronJobName string) error
}

type K8sClient struct {
	baseURL      string
	namespace    string
	token        string
	httpClient   *http.Client
	waitTimeout  time.Duration
	pollInterval time.Duration
}

func newK8sClient(baseURL, namespace, token string, httpClient *http.Client) *K8sClient {
	if httpClient == nil {
		httpClient = &http.Client{Timeout: 30 * time.Second}
	}
	return &K8sClient{
		baseURL:      strings.TrimRight(baseURL, "/"),
		namespace:    namespace,
		token:        strings.TrimSpace(token),
		httpClient:   httpClient,
		waitTimeout:  90 * time.Second,
		pollInterval: 2 * time.Second,
	}
}

func newInClusterK8sClient() (*K8sClient, error) {
	host := os.Getenv("KUBERNETES_SERVICE_HOST")
	port := envOrDefault("KUBERNETES_SERVICE_PORT", "443")
	if host == "" {
		return nil, fmt.Errorf("KUBERNETES_SERVICE_HOST not set (not running in cluster)")
	}
	tokenBytes, err := os.ReadFile(serviceAccountTokenPath)
	if err != nil {
		return nil, fmt.Errorf("read serviceaccount token: %w", err)
	}
	caBytes, err := os.ReadFile(serviceAccountCAPath)
	if err != nil {
		return nil, fmt.Errorf("read serviceaccount ca: %w", err)
	}
	pool := x509.NewCertPool()
	if !pool.AppendCertsFromPEM(caBytes) {
		return nil, fmt.Errorf("failed to append serviceaccount ca cert")
	}

	ns := os.Getenv("POD_NAMESPACE")
	if ns == "" {
		if nsBytes, err := os.ReadFile(serviceAccountNSPath); err == nil {
			ns = strings.TrimSpace(string(nsBytes))
		}
	}
	if ns == "" {
		ns = defaultRagflowNamespace
	}

	baseURL := fmt.Sprintf("https://%s:%s", host, port)
	if strings.Contains(host, ":") && !strings.HasPrefix(host, "[") {
		baseURL = fmt.Sprintf("https://[%s]:%s", host, port)
	}

	httpClient := &http.Client{
		Timeout: 30 * time.Second,
		Transport: &http.Transport{
			TLSClientConfig: &tls.Config{
				RootCAs:    pool,
				MinVersion: tls.VersionTLS12,
			},
		},
	}
	return newK8sClient(baseURL, ns, string(tokenBytes), httpClient), nil
}

func (c *K8sClient) doRequest(ctx context.Context, method, path string, contentType string, body []byte) ([]byte, error) {
	var reader io.Reader
	if body != nil {
		reader = bytes.NewReader(body)
	}
	req, err := http.NewRequestWithContext(ctx, method, c.baseURL+path, reader)
	if err != nil {
		return nil, err
	}
	if c.token != "" {
		req.Header.Set("Authorization", "Bearer "+c.token)
	}
	req.Header.Set("Accept", "application/json")
	if contentType != "" {
		req.Header.Set("Content-Type", contentType)
	}

	resp, err := c.httpClient.Do(req)
	if err != nil {
		return nil, err
	}
	defer resp.Body.Close()

	respBody, err := io.ReadAll(resp.Body)
	if err != nil {
		return nil, err
	}
	if resp.StatusCode < 200 || resp.StatusCode >= 300 {
		return nil, fmt.Errorf("k8s %s %s returned HTTP %d: %s", method, path, resp.StatusCode, string(respBody))
	}
	return respBody, nil
}

type k8sDeploymentResp struct {
	Spec struct {
		Replicas *int `json:"replicas"`
	} `json:"spec"`
	Status struct {
		ReadyReplicas int `json:"readyReplicas"`
	} `json:"status"`
}

type k8sPodListResp struct {
	Items []struct {
		Metadata struct {
			Name              string    `json:"name"`
			CreationTimestamp time.Time `json:"creationTimestamp"`
		} `json:"metadata"`
		Status struct {
			Phase     string     `json:"phase"`
			StartTime *time.Time `json:"startTime"`
		} `json:"status"`
	} `json:"items"`
}

func (c *K8sClient) GetStackState(ctx context.Context) (*StackState, error) {
	depPath := fmt.Sprintf("/apis/apps/v1/namespaces/%s/deployments/ragflow", c.namespace)
	depBody, err := c.doRequest(ctx, http.MethodGet, depPath, "", nil)
	if err != nil {
		return nil, fmt.Errorf("get deployment ragflow: %w", err)
	}
	var dep k8sDeploymentResp
	if err := json.Unmarshal(depBody, &dep); err != nil {
		return nil, fmt.Errorf("decode deployment ragflow: %w", err)
	}
	replicas := 1
	if dep.Spec.Replicas != nil {
		replicas = *dep.Spec.Replicas
	}

	state := &StackState{
		Replicas:      replicas,
		ReadyReplicas: dep.Status.ReadyReplicas,
	}

	sel := url.QueryEscape("app.kubernetes.io/component=ragflow")
	podsPath := fmt.Sprintf("/api/v1/namespaces/%s/pods?labelSelector=%s", c.namespace, sel)
	podsBody, err := c.doRequest(ctx, http.MethodGet, podsPath, "", nil)
	if err != nil {
		return nil, fmt.Errorf("list ragflow pods: %w", err)
	}
	var pods k8sPodListResp
	if err := json.Unmarshal(podsBody, &pods); err != nil {
		return nil, fmt.Errorf("decode ragflow pods: %w", err)
	}

	for _, pod := range pods.Items {
		state.HasPod = true
		if pod.Status.StartTime == nil || pod.Status.StartTime.IsZero() {
			// Keep PodLastStart zero to signal fail-safe startup state.
			state.PodLastStart = time.Time{}
			return state, nil
		}
		candidate := pod.Metadata.CreationTimestamp.UTC()
		if pod.Status.StartTime.UTC().After(candidate) {
			candidate = pod.Status.StartTime.UTC()
		}
		if candidate.After(state.PodLastStart) {
			state.PodLastStart = candidate
		}
	}
	return state, nil
}

func (c *K8sClient) ScaleWorkload(ctx context.Context, resource, name string, replicas int) error {
	path := fmt.Sprintf("/apis/apps/v1/namespaces/%s/%s/%s/scale", c.namespace, resource, name)
	payload := fmt.Sprintf(`{"spec":{"replicas":%d}}`, replicas)
	if _, err := c.doRequest(ctx, http.MethodPatch, path, "application/merge-patch+json", []byte(payload)); err != nil {
		return fmt.Errorf("scale %s/%s to %d: %w", resource, name, replicas, err)
	}
	return nil
}

func (c *K8sClient) WaitPodsGone(ctx context.Context, labelSelector string, timeout, pollInterval time.Duration) error {
	if pollInterval <= 0 {
		pollInterval = 2 * time.Second
	}
	deadline := time.Now().Add(timeout)
	sel := url.QueryEscape(labelSelector)
	path := fmt.Sprintf("/api/v1/namespaces/%s/pods?labelSelector=%s", c.namespace, sel)

	for {
		body, err := c.doRequest(ctx, http.MethodGet, path, "", nil)
		if err != nil {
			return fmt.Errorf("poll pods %s: %w", labelSelector, err)
		}
		var pods k8sPodListResp
		if err := json.Unmarshal(body, &pods); err != nil {
			return fmt.Errorf("decode polled pods: %w", err)
		}
		if len(pods.Items) == 0 {
			return nil
		}
		if time.Now().After(deadline) {
			return fmt.Errorf("timeout waiting for pods (%s) to terminate: %d remaining", labelSelector, len(pods.Items))
		}
		select {
		case <-ctx.Done():
			return ctx.Err()
		case <-time.After(pollInterval):
		}
	}
}

func (c *K8sClient) SuspendCronJob(ctx context.Context, name string) error {
	path := fmt.Sprintf("/apis/batch/v1/namespaces/%s/cronjobs/%s", c.namespace, name)
	payload := `{"spec":{"suspend":true}}`
	if _, err := c.doRequest(ctx, http.MethodPatch, path, "application/merge-patch+json", []byte(payload)); err != nil {
		return fmt.Errorf("suspend cronjob %s: %w", name, err)
	}
	return nil
}

// ShutdownStackOrdered scales down ragflow first, waits for its pods to terminate,
// then scales down infinity and redis, and finally suspends the exporter CronJob.
func (c *K8sClient) ShutdownStackOrdered(ctx context.Context, cronJobName string) error {
	log.Printf("Auto-shutdown 1/4: scaling deployment/ragflow to 0...")
	if err := c.ScaleWorkload(ctx, "deployments", "ragflow", 0); err != nil {
		return err
	}

	log.Printf("Auto-shutdown 2/4: waiting for ragflow pods to terminate (timeout %s)...", c.waitTimeout)
	if err := c.WaitPodsGone(ctx, "app.kubernetes.io/component=ragflow", c.waitTimeout, c.pollInterval); err != nil {
		return err
	}

	log.Printf("Auto-shutdown 3/4: scaling statefulsets ragflow-infinity and ragflow-redis to 0...")
	if err := c.ScaleWorkload(ctx, "statefulsets", "ragflow-infinity", 0); err != nil {
		return err
	}
	if err := c.ScaleWorkload(ctx, "statefulsets", "ragflow-redis", 0); err != nil {
		return err
	}

	if cronJobName != "" {
		log.Printf("Auto-shutdown 4/4: suspending cronjob/%s...", cronJobName)
		if err := c.SuspendCronJob(ctx, cronJobName); err != nil {
			return err
		}
	}
	log.Printf("Auto-shutdown completed cleanly.")
	return nil
}
