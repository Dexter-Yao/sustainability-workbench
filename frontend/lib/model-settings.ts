// ABOUTME(en): Reads the local model setting projection and submits write-only credential updates.
import { parseErrorResponse } from "./api-error";
import { localApiFetch } from "./local-session";

export interface ModelProfile {
  id: string;
  provider: string;
  model: string;
  endpoint: string;
  has_api_key: boolean;
}

export interface EditableModelProfile extends Omit<ModelProfile, "has_api_key"> {
  api_key?: string;
}

export interface ModelSettings {
  revision: string;
  profiles: ModelProfile[];
  default_profile_id: string | null;
  pending_restart: boolean;
  presets: Record<string, string>;
  active_model_names: Record<string, string>;
}

const endpoint = "/api/runtime/model-settings";

export async function fetchModelSettings(): Promise<ModelSettings> {
  const response = await localApiFetch(endpoint);
  if (!response.ok) throw await parseErrorResponse(response, "模型设置读取失败");
  return (await response.json()) as ModelSettings;
}

export async function saveModelSettings(
  revision: string,
  profiles: EditableModelProfile[],
  defaultProfileId: string | null,
): Promise<ModelSettings> {
  const response = await localApiFetch(endpoint, {
    method: "PUT",
    headers: { "Content-Type": "application/json" },
    body: JSON.stringify({
      expected_revision: revision,
      profiles,
      default_profile_id: defaultProfileId,
    }),
  });
  if (!response.ok) throw await parseErrorResponse(response, "模型设置保存失败");
  return (await response.json()) as ModelSettings;
}
