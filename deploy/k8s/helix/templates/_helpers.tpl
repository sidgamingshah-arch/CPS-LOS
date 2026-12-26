{{- /* Every define below is pinned whole by scripts/_deploy_k8s_lint.py (docs/DEPLOYMENT-K8S.md). Change one only
together with its pin and its criterion. */ -}}

{{- define "helix.selectorLabels" -}}
app.kubernetes.io/name: {{ .name }}
app.kubernetes.io/part-of: helix
{{- end -}}

{{- define "helix.labels" -}}
app.kubernetes.io/name: {{ .name }}
app.kubernetes.io/part-of: helix
app.kubernetes.io/component: {{ .kind | lower }}
{{- end -}}

{{- define "helix.image" -}}
{{- $image := required (printf "images.%s is required: the image by digest" .name) (index .Values.images .name) -}}
{{- if not (regexMatch "^[^@\\s]+@sha256:[0-9a-f]{64}$" $image) -}}
{{- fail (printf "images.%s must be pinned by @sha256:<64 hex>" .name) -}}
{{- end -}}
{{- $image -}}
{{- end -}}

{{- define "helix.env" -}}
{{- $v := .Values -}}
{{- range $name, $value := .svc.environment }}
- name: {{ $name }}
  value: {{ $value | replace "{db_host}" $v.database.host | replace "{object_store_endpoint}" $v.objectStore.endpoint | replace "{object_store_bucket}" $v.objectStore.bucket | replace "{object_store_region}" $v.objectStore.region | replace "{object_store_path_style}" $v.objectStore.pathStyle | replace "{ui_hostname}" $v.hosts.ui | replace "{api_hostname}" $v.hosts.api | replace "{ingress_proxy_cidrs}" (join "," $v.network.ingressProxyCidrs) | replace "{pod_cidrs}" (join "," $v.network.podCidrs) | quote }}
{{- end }}
{{- range $name, $url := .svc.calls }}
- name: {{ $name }}
  value: {{ $url | quote }}
{{- end }}
{{- range $secret := .svc.secrets }}
{{- $ref := required (printf "secrets.%s is required: a Secret name and key" $secret) (index $v.secrets $secret) }}
- name: {{ $secret }}
  valueFrom:
    secretKeyRef:
      name: {{ $ref.secretName | quote }}
      key: {{ $ref.key | quote }}
{{- end }}
{{- end -}}

{{- define "helix.resources" -}}
requests:
  cpu: {{ printf "%dm" (div (mul (int64 .cpu) 1000) 1024) | quote }}
  memory: {{ printf "%dMi" (int64 .memory) | quote }}
limits:
  memory: {{ printf "%dMi" (int64 .memory) | quote }}
{{- end -}}

{{- define "helix.podSecurity" -}}
seccompProfile:
  type: RuntimeDefault
{{- if eq .kind "UI" }}
runAsNonRoot: true
runAsUser: 101
{{- else if ne .kind "MODULE" }}
runAsNonRoot: true
runAsUser: 10001
{{- end }}
{{- end -}}

{{- define "helix.containerSecurity" -}}
privileged: false
allowPrivilegeEscalation: false
readOnlyRootFilesystem: false
capabilities:
  drop:
    - ALL
{{- end -}}

{{- define "helix.probes" -}}
startupProbe:
  httpGet:
    path: {{ .health }}
    port: http
    httpHeaders:
      - name: Host
        value: localhost
  periodSeconds: 10
  timeoutSeconds: 10
  failureThreshold: {{ if eq .kind "MODULE" }}60{{ else }}30{{ end }}
readinessProbe:
  httpGet:
    path: {{ .health }}
    port: http
    httpHeaders:
      - name: Host
        value: localhost
  periodSeconds: 30
  timeoutSeconds: 10
  failureThreshold: 10
livenessProbe:
  httpGet:
    path: {{ .health }}
    port: http
    httpHeaders:
      - name: Host
        value: localhost
  periodSeconds: 30
  timeoutSeconds: 10
  failureThreshold: 10
{{- end -}}

{{- define "helix.edges" -}}
{{- $callee := .name -}}
{{- $callers := list -}}
{{- range $caller, $c := .cat.services -}}
{{- range $env, $url := $c.calls -}}
{{- if hasPrefix (printf "http://%s:" $callee) $url -}}
{{- $callers = append $callers $caller -}}
{{- end -}}
{{- end -}}
{{- end -}}
{{- $callers | uniq | sortAlpha | join "," -}}
{{- end -}}

{{- define "helix.peers" -}}
{{- range $peer := . }}
{{- if $peer }}
- podSelector:
    matchLabels:
      app.kubernetes.io/name: {{ $peer }}
      app.kubernetes.io/part-of: helix
{{- end }}
{{- end }}
{{- end -}}

{{- define "helix.ingressRules" -}}
- from:
    {{- include "helix.peers" (splitList "," (include "helix.edges" (dict "cat" .cat "name" .name))) | nindent 4 }}
    {{- if or (eq .svc.kind "GATEWAY") (eq .svc.kind "UI") }}
    - namespaceSelector:
        matchLabels:
          {{- range $k, $val := .Values.network.ingressController.namespaceSelector }}
          {{ $k }}: {{ $val | quote }}
          {{- end }}
      podSelector:
        matchLabels:
          {{- range $k, $val := .Values.network.ingressController.podSelector }}
          {{ $k }}: {{ $val | quote }}
          {{- end }}
    {{- end }}
  ports:
    - protocol: TCP
      port: {{ .svc.port }}
{{- end -}}

{{- define "helix.egressRules" -}}
{{- range $env, $url := .svc.calls }}
{{- $hostPort := splitList ":" (trimPrefix "http://" $url) }}
- to:
    {{- include "helix.peers" (list (index $hostPort 0)) | nindent 4 }}
  ports:
    - protocol: TCP
      port: {{ index $hostPort 1 }}
{{- end }}
- to:
    - namespaceSelector:
        matchLabels:
          {{- range $k, $val := .Values.network.dns.namespaceSelector }}
          {{ $k }}: {{ $val | quote }}
          {{- end }}
      podSelector:
        matchLabels:
          {{- range $k, $val := .Values.network.dns.podSelector }}
          {{ $k }}: {{ $val | quote }}
          {{- end }}
  ports:
    - protocol: UDP
      port: 53
    - protocol: TCP
      port: 53
{{- if eq .svc.kind "JAVA" }}
- to:
    {{- range $cidr := .Values.network.databaseCidrs }}
    - ipBlock:
        cidr: {{ $cidr | quote }}
    {{- end }}
  ports:
    - protocol: TCP
      port: 5432
- to:
    {{- range $cidr := .Values.network.objectStoreCidrs }}
    - ipBlock:
        cidr: {{ $cidr | quote }}
    {{- end }}
  ports:
    - protocol: TCP
      port: 443
{{- end }}
{{- end -}}

{{- define "helix.ingressAnnotations" -}}
{{- toYaml .Values.ingress.annotations -}}
{{- end -}}
