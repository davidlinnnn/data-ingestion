{{/* Names and labels. Every object is named <release>-<part>. */}}
{{- define "kp.name" -}}{{ .Release.Name }}{{- end }}

{{- define "kp.labels" -}}
app.kubernetes.io/name: knowledge-platform
app.kubernetes.io/instance: {{ .Release.Name }}
app.kubernetes.io/managed-by: {{ .Release.Service }}
{{- end }}

{{/* Selector labels of one component: (dict "root" $ "component" "api") */}}
{{- define "kp.selector" -}}
app.kubernetes.io/instance: {{ .root.Release.Name }}
app.kubernetes.io/component: {{ .component }}
{{- end }}

{{- define "kp.require" -}}
{{- if not .value }}{{ fail (printf "%s is required" .name) }}{{ end }}
{{- end }}

{{- define "kp.admissionImage" -}}
{{- include "kp.require" (dict "value" .Values.image.admission.tag "name" "image.admission.tag") -}}
{{ .Values.image.admission.repository }}:{{ .Values.image.admission.tag }}
{{- end }}

{{/* Non-root with the image's numeric USER; nothing gained at run time. */}}
{{- define "kp.podSecurity" -}}
securityContext:
  runAsNonRoot: true
  seccompProfile: {type: RuntimeDefault}
{{- with .Values.imagePullSecrets }}
imagePullSecrets: {{ toJson . }}
{{- end }}
{{- end }}

{{- define "kp.containerSecurity" -}}
securityContext:
  allowPrivilegeEscalation: false
  capabilities: {drop: [ALL]}
{{- end }}

{{/* A secret reference {name, key} as an env entry: (dict "env" "X" "ref" .Values.x "name" "x") */}}
{{- define "kp.secretEnv" -}}
{{- if not (and .ref.name .ref.key) }}{{ fail (printf "%s needs name and key" .name) }}{{ end -}}
- name: {{ .env }}
  valueFrom: {secretKeyRef: {name: {{ .ref.name | quote }}, key: {{ .ref.key | quote }}}}
{{- end }}

{{/* AWS_* of one role: (dict "root" $ "role" "api") */}}
{{- define "kp.storageCredentials" -}}
{{- $secret := get .root.Values.storage.credentialsSecretByRole .role | default .root.Values.storage.credentialsSecret -}}
{{- if not $secret }}{{ fail (printf "storage.credentialsSecret (or credentialsSecretByRole.%s) is required" .role) }}{{ end -}}
- name: AWS_ACCESS_KEY_ID
  valueFrom: {secretKeyRef: {name: {{ $secret | quote }}, key: AWS_ACCESS_KEY_ID}}
- name: AWS_SECRET_ACCESS_KEY
  valueFrom: {secretKeyRef: {name: {{ $secret | quote }}, key: AWS_SECRET_ACCESS_KEY}}
{{- end }}

{{/* What every admission container reads: the ConfigMap and the database URL. */}}
{{- define "kp.admissionEnv" -}}
envFrom:
  - configMapRef: {name: {{ include "kp.name" . }}-admission}
env:
{{- include "kp.secretEnv" (dict "env" "KP_ADMISSION_DATABASE_URL" "ref" .Values.database.url "name" "database.url") | nindent 2 }}
{{- end }}

{{/* Restarts a long-running pod when a setting it reads changes; KP_ADOPTION is the CronJob's only,
whose every run starts a pod that reads the current value. */}}
{{- define "kp.configChecksum" -}}
checksum/admission: {{ omit (include "kp.admissionConfig" . | fromJson) "KP_ADOPTION" | toJson | sha256sum }}
{{- end }}

{{- define "kp.podAnnotations" -}}
{{- with .Values.podAnnotations }}{{ toYaml . }}{{ end }}
{{- end }}

{{/* The Worker Deployment name of a Processing Profile version: paper-pdf@1 -> paper-pdf-1. */}}
{{- define "kp.deploymentName" -}}{{ regexReplaceAll "@" . "-" }}{{- end }}

{{/* A Kubernetes name part from an image tag: lower case, "_" and "." as "-". */}}
{{- define "kp.tagPart" -}}{{ lower . | replace "_" "-" | replace "." "-" }}{{- end }}

{{/*
The checks of the deployment values (#137, #541). Each fails the render with the reason:
  - a version's current is not among its builds;
  - an adopted version has no build in profiles;
  - a version declares a queue that workers.queues does not run (replicas 0 or no entry);
  - a version's models (served model names, #562) is not a map, or has a key other than vlm,
    summary or d3, or one the version does not declare; a value that is not a string.
*/}}
{{- define "kp.checkProfiles" -}}
{{- $queues := include "kp.queues" . | fromJsonArray -}}
{{- range $name, $entry := .Values.profiles }}{{ if $entry }}
  {{- if not (regexMatch "^[a-z0-9]+(-[a-z0-9]+)*-[1-9][0-9]*$" $name) }}
    {{- fail (printf "profiles.%s is not a Worker Deployment name such as paper-pdf-1" $name) }}
  {{- end }}
  {{- if not $entry.builds }}{{ fail (printf "profiles.%s.builds is empty" $name) }}{{ end }}
  {{- if not (has $entry.current $entry.builds) }}
    {{- fail (printf "profiles.%s.current %v is not among its builds %v" $name $entry.current $entry.builds) }}
  {{- end }}
  {{- range $entry.builds }}
    {{- if not (regexMatch "^[A-Za-z0-9]([A-Za-z0-9_.-]{0,61}[A-Za-z0-9])?$" (toString .)) }}
      {{- fail (printf "profiles.%s.builds: %v is not an image tag that fits a label value" $name .) }}
    {{- end }}
  {{- end }}
  {{- $declared := $entry.queues | default $queues }}
  {{- if not (has "orchestration" $declared) }}{{ fail (printf "profiles.%s.queues lacks orchestration" $name) }}{{ end }}
  {{- range $declared }}
    {{- if not (has . $queues) }}{{ fail (printf "profiles.%s.queues: %s is not a queue" $name .) }}{{ end }}
    {{- $worker := get $.Values.workers.queues . }}
    {{- if or (not $worker) (lt (int (default 0 $worker.replicas)) 1) }}
      {{- fail (printf "profiles.%s declares the %s queue, but workers.queues.%s runs no pod" $name . .) }}
    {{- end }}
  {{- end }}
  {{- if and $entry.models (not (kindIs "map" $entry.models)) }}
    {{- fail (printf "profiles.%s.models is not a map of queues to served model names" $name) }}
  {{- end }}
  {{- range $service, $model := $entry.models }}
    {{- if and (not (kindIs "invalid" $model)) (not (kindIs "string" $model)) }}
      {{- fail (printf "profiles.%s.models.%s is not a string" $name $service) }}
    {{- end }}
    {{- if not (has $service (list "vlm" "summary" "d3")) }}
      {{- fail (printf "profiles.%s.models.%s is not a model service: vlm, summary or d3" $name $service) }}
    {{- end }}
    {{- if not (has $service $declared) }}
      {{- fail (printf "profiles.%s.models.%s names a queue that %s does not declare" $name $service $name) }}
    {{- end }}
  {{- end }}
{{- end }}{{ end }}
{{- range $type, $entry := .Values.admission.adoption }}
  {{- if and $entry (ne (toString $entry.version) "none") }}
    {{- $deployment := include "kp.deploymentName" (toString $entry.version) }}
    {{- if not (get $.Values.profiles $deployment) }}
      {{- fail (printf "admission.adoption.%s adopts %s, which has no build in profiles (no %s)" $type $entry.version $deployment) }}
    {{- end }}
  {{- end }}
{{- end }}
{{- end }}

{{/* KP_ADOPTION: each entry with the queues of its version's profiles entry. */}}
{{- define "kp.adoption" -}}
{{- $out := dict -}}
{{- range $type, $entry := .Values.admission.adoption }}{{ if $entry }}
  {{- $item := pick $entry "declaration" "version" "refresh" "withdrawn" "kept" }}
  {{- if ne (toString $entry.version) "none" }}
    {{- $profile := get $.Values.profiles (include "kp.deploymentName" (toString $entry.version)) }}
    {{- $_ := set $item "queues" ($profile.queues | default (include "kp.queues" . | fromJsonArray)) }}
  {{- end }}
  {{- $_ := set $out $type $item }}
{{- end }}{{ end }}
{{- toJson $out }}
{{- end }}

{{/* Every queue a profile may declare (profiles/README.md Shape), in its order; a version without
queues runs all of them. */}}
{{- define "kp.queues" -}}["orchestration","inference","vlm","summary","d3"]{{- end }}

{{/* The admission ConfigMap's data, also hashed into each admission pod's annotations. */}}
{{- define "kp.admissionConfig" -}}
{{- include "kp.require" (dict "value" .Values.deployment "name" "deployment") -}}
{{- $data := dict
  "KP_DEPLOYMENT" .Values.deployment
  "KP_AUTHZ_PROVIDER" "allow-all"
  "KP_ADMISSION_PUBLIC_URL" .Values.admission.publicUrl
  "KP_ADMISSION_API_PORT" (toString .Values.admission.api.port)
  "TEMPORAL_ADDRESS" .Values.temporal.address
  "TEMPORAL_NAMESPACE" .Values.temporal.namespace
  "KP_S3_ENDPOINT" .Values.storage.endpoint
  "KP_S3_BUCKET" .Values.storage.bucket
  "AWS_REGION" .Values.storage.region
  "KP_CREDENTIALS" (toJson .Values.admission.credentials)
  "KP_SOURCES" (toJson .Values.admission.sources)
  "KP_PIPELINES" (toJson .Values.admission.pipelines)
  "KP_AUTHZ_PEP_CREDENTIALS" (toJson .Values.admission.pepCredentials)
  "KP_HANDOFF_DECLARATIONS" (toJson .Values.admission.handoffDeclarations)
  "KP_ADOPTION" (include "kp.adoption" .)
-}}
{{- with .Values.admission.maxFileSize }}{{ $_ := set $data "KP_MAX_FILE_SIZE" (toString .) }}{{ end -}}
{{- with .Values.admission.pauseBacklog }}{{ $_ := set $data "KP_PAUSE_BACKLOG" (toString .) }}{{ end -}}
{{- toJson $data }}
{{- end }}

{{/* The api's address inside the cluster: the workers' KP_ADMISSION_URL, the projection's platform. */}}
{{- define "kp.apiUrl" -}}
http://{{ include "kp.name" . }}-api:{{ .Values.admission.api.port }}
{{- end }}
