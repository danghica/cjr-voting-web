import { defineRailway, github, project, service, volume } from "railway/iac";

export default defineRailway(() => {
  const votingVolume = volume("voting-volume", { alerts: { usage: { "100": {}, "80": {}, "95": {} } }, allowOnlineResize: true, region: "europe-west4-drams3a", sizeMB: 5000 });
  const voting = service("voting", {
    source: github("danghica/cjr-voting-web", { branch: "main" }),
    build: { buildEnvironment: "V3", builder: "DOCKERFILE", dockerfilePath: "Dockerfile" },
    healthcheck: "/health",
    healthcheckTimeout: 300,
    deploy: { restartPolicyType: "ON_FAILURE", restartPolicyMaxRetries: 5 },
    replicas: { "europe-west4-drams3a": 1 },
    volumeMounts: { "/data": votingVolume },
  });

  return project("ranked-choice-voting", {
    variables: { managed: false },
    resources: [voting, votingVolume],
  });
});
