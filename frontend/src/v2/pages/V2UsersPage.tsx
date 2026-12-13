import { FormEvent, useState } from "react";

import { useCreateUser, useDeleteUser, useUpdateUser, useUsers, useUploadUserAvatar, useDeleteUserAvatar } from "../../api/users";
import { UserAvatar } from "../../components/UserAvatar";
import type { ManagedUser } from "../../types/api";
import { useAgents } from "../../api/agents";
import { useSessionStore } from "../../stores/sessionStore";
import { v2toast, extractErrorMessage } from "../toast";
import { useI18n } from "../../lib/i18n";

const channels = {
  telegram_id:"Telegram ID", whatsapp_user:"WhatsApp", teams_id:"Teams ID",
  google_chat_email:"Google Chat", kapso_id:"Kapso ID", kapso_number:"Kapso",
};

function UserDetails({user}:{user:ManagedUser}) {
  const {locale,t}=useI18n();
  const es=locale==="es";
  const update=useUpdateUser();
  const upload=useUploadUserAvatar();
  const remove=useDeleteUserAvatar();
  const onError=(e:unknown)=>v2toast.error(extractErrorMessage(e,t("v2.updateFailed")));
  async function save(event:FormEvent<HTMLFormElement>) {
    event.preventDefault();
    const form=event.currentTarget;
    const fields=new FormData(form);
    const payload:Record<string,unknown>={};
    for(const field of ["display_name",...Object.keys(channels)] as (keyof ManagedUser)[]) {
      const value=String(fields.get(field)??"").trim();
      if(value!==(user[field]??"")) payload[field]=value || null;
    }
    if(fields.get("password")) payload.password=fields.get("password");
    if(!Object.keys(payload).length) return;
    try {
      await update.mutateAsync({userId:user.id,payload});
      const password=form.querySelector<HTMLInputElement>('input[type="password"]');
      if(password) password.value="";
      v2toast.success(es?"Cuenta actualizada":"Account updated");
    } catch(error) {onError(error);}
  }
  return <details>
    <summary>{es?"Perfil y canales":"Profile and channels"}</summary>
    <form onSubmit={save} className="v2-field">
      <label>{t("v2.displayName")}<input name="display_name" className="v2-input" defaultValue={user.display_name} required/></label>
      <label>{es?"Cambiar foto":"Change photo"}<input type="file" accept="image/png,image/jpeg,image/webp" disabled={upload.isPending || remove.isPending}
        onChange={e=>{
          const file=e.target.files?.[0];
          if(file) upload.mutate({userId:user.id,file},{onError});
          e.target.value="";
        }}/></label>
      {user.has_avatar && <button type="button" className="v2-btn v2-btn-secondary" disabled={upload.isPending || remove.isPending}
        onClick={()=>remove.mutate(user.id,{onError})}>{es?"Quitar foto":"Remove photo"}</button>}
      {Object.entries(channels).map(([key,name])=><label key={key}>{name}
        <input className="v2-input" name={key} defaultValue={user[key as keyof typeof channels]??""}/>
      </label>)}
      {user.auth_source==="local" && <label>{t("v2.newPassword")}
        <input type="password" className="v2-input" name="password" minLength={8} autoComplete="new-password"/>
        <small>{t("users.passwordHint")}</small>
      </label>}
      <button className="v2-btn v2-btn-primary" disabled={update.isPending}>{t("v2.save")}</button>
    </form>
  </details>;
}

export function V2UsersPage() {
  const { t, locale } = useI18n();
  const currentUser = useSessionStore((state) => state.user);
  const admin = currentUser?.role === "admin";
  const { data: users, isLoading, isError, refetch } = useUsers(admin);
  const { data: agents } = useAgents();
  const createUser = useCreateUser();
  const updateUser = useUpdateUser();
  const deleteUser = useDeleteUser();
  const [assigned, setAssigned] = useState<string[]>([]);

  const [username, setUsername] = useState("");
  const [password, setPassword] = useState("");
  const [displayName, setDisplayName] = useState("");
  const [role, setRole] = useState<"admin" | "user">("user");
  const [formError, setFormError] = useState<string | null>(null);

  async function onSubmit(event: FormEvent<HTMLFormElement>) {
    event.preventDefault();
    setFormError(null);
    try {
      await createUser.mutateAsync({
        username: username.trim(),
        password,
        display_name: displayName.trim() || username.trim(),
        role,
        is_active: true,
        assigned_agent_ids: role === "user" ? assigned : [],
      });
      setUsername("");
      setPassword("");
      setDisplayName("");
      setRole("user");
      setAssigned([]);
      v2toast.success(t("v2.userCreated", { name: username }));
    } catch (error) {
      setFormError(extractErrorMessage(error, t("v2.userCreationFailed")));
    }
  }

  async function onToggleActive(userId: string, isActive: boolean, name: string) {
    try {
      await updateUser.mutateAsync({ userId, payload: { is_active: !isActive } });
      v2toast.success(isActive ? t("v2.userDeactivated", { name }) : t("v2.userActivated", { name }));
    } catch (error) {
      v2toast.error(extractErrorMessage(error, t("v2.updateFailed")));
    }
  }

  async function onRoleChange(userId: string, newRole: string, name: string) {
    try {
      await updateUser.mutateAsync({ userId, payload: { role: newRole } });
      v2toast.success(t("v2.roleChanged", { name, role: newRole }));
    } catch (error) {
      v2toast.error(extractErrorMessage(error, t("v2.roleChangeFailed")));
    }
  }

  async function onDelete(userId: string, name: string) {
    if (!window.confirm(`${t("v2.delete")} · ${name}?`)) return;
    try {
      await deleteUser.mutateAsync(userId);
      v2toast.success(t("v2.userDeleted", { name }));
    } catch (error) {
      v2toast.error(extractErrorMessage(error, t("v2.deleteFailed")));
    }
  }

  if (!admin) return <p>{t("v2.adminAccessRequired")}</p>;
  if (isError) return <button onClick={() => void refetch()}>{t("v2.retry")}</button>;

  function assignments(ids: string[], onChange: (next: string[]) => void) {
    return <details>
      <summary>{locale === "es" ? "Agentes asignados" : "Assigned agents"} ({ids.length})</summary>
      {agents?.map(a => <label style={{display: "block"}} key={a.id}>
        <input type="checkbox" checked={ids.includes(a.id)} disabled={updateUser.isPending}
          onChange={e => onChange(e.target.checked ? [...ids,a.id] : ids.filter(id=>id!==a.id))} />
        {" "}{a.friendly_name || a.name}
      </label>)}
    </details>;
  }

  return (
    <div>
      <div className="v2-page-header">
        <div>
          <h1 className="v2-page-title">{t("v2.users")}</h1>
          <p className="v2-page-subtitle">{(users ?? []).length} {t("v2.accountsWithAccess")}</p>
        </div>
      </div>

      <div style={{ display: "grid", gridTemplateColumns: "minmax(300px, 380px) 1fr", gap: 20, alignItems: "start" }}>
        <form className="v2-card" onSubmit={onSubmit}>
          <div className="v2-card-header">
            <h2 className="v2-card-title">{t("v2.newUser")}</h2>
          </div>
          <div className="v2-card-body" style={{ display: "flex", flexDirection: "column", gap: 14 }}>
            <div className="v2-field">
              <label htmlFor="user-login" className="v2-field-label">{t("v2.username")}</label>
              <input id="user-login" className="v2-input" value={username} onChange={(e) => setUsername(e.target.value)} required autoComplete="off" />
            </div>
            <div className="v2-field">
              <label htmlFor="user-display" className="v2-field-label">{t("v2.displayName")}</label>
              <input id="user-display" className="v2-input" value={displayName} onChange={(e) => setDisplayName(e.target.value)} placeholder={username || t("v2.fullName")} />
            </div>
            <div className="v2-field">
              <label htmlFor="user-password" className="v2-field-label">{t("v2.password")}</label>
              <input id="user-password" className="v2-input" type="password" value={password} onChange={(e) => setPassword(e.target.value)} required minLength={8} autoComplete="new-password" />
              <small>{t("users.passwordHint")}</small>
            </div>
            <div className="v2-field">
              <label htmlFor="user-role" className="v2-field-label">{t("v2.role")}</label>
              <select id="user-role" className="v2-select" value={role} onChange={(e) => setRole(e.target.value as "admin" | "user")}>
                <option value="user">{t("v2.userRole")}</option>
                <option value="admin">{t("v2.adminRole")}</option>
              </select>
            </div>
            {role === "user" && assignments(assigned, setAssigned)}
            {formError ? <p className="v2-field-error">{formError}</p> : null}
            <button type="submit" className="v2-btn v2-btn-primary" disabled={createUser.isPending}>
              {createUser.isPending ? t("v2.creating") : t("v2.createUser")}
            </button>
          </div>
        </form>

        <section className="v2-card">
          <div className="v2-card-header">
            <h2 className="v2-card-title">{t("v2.accounts")}</h2>
          </div>
          <div>
            {isLoading ? (
              <div style={{ padding: 20 }}>
                {[1, 2, 3].map((i) => <div key={i} className="v2-skeleton" style={{ height: 52, marginBottom: 8 }} />)}
              </div>
            ) : (users ?? []).length === 0 ? (
              <div className="v2-empty">
                <p className="v2-empty-title">{t("v2.noUsers")}</p>
              </div>
            ) : (
              (users ?? []).map((user) => (
                <div key={user.id} style={{ display: "flex", alignItems: "center", gap: 14, padding: "14px 20px", borderBottom: "1px solid var(--v2-border)" }}>
                  <UserAvatar user={user} sizeClass="h-9 w-9" />
                  <div style={{ flex: 1, minWidth: 0 }}>
                    <div className="v2-agent-name">
                      {user.display_name || user.username}
                      {user.id === currentUser?.id ? <span style={{ color: "var(--v2-text-muted)", fontWeight: 400 }}> {t("v2.you")}</span> : null}
                    </div>
                    <div className="v2-agent-meta">
                      @{user.username} · {user.auth_source}{user.email ? ` · ${user.email}` : ""}
                    </div>
                    {user.role === "user" && assignments(user.assigned_agent_ids, ids =>
                      updateUser.mutate({userId: user.id, payload: {assigned_agent_ids: ids}}, {
                        onError: e => v2toast.error(extractErrorMessage(e,t("v2.updateFailed"))),
                      }))}
                    <UserDetails user={user}/>
                  </div>
                  <span className="v2-pill" data-tone={user.is_active ? "success" : "neutral"}>
                    <span className="v2-pill-dot" />
                    {user.is_active ? t("v2.active") : t("v2.inactive")}
                  </span>
                  <select
                    aria-label={`${t("v2.role")} · ${user.username}`}
                    className="v2-select"
                    style={{ width: 100, padding: "5px 8px", fontSize: 12.5 }}
                    value={user.role}
                    onChange={(e) => void onRoleChange(user.id, e.target.value, user.display_name || user.username)}
                    disabled={user.id === currentUser?.id}
                  >
                    <option value="user">{t("v2.user")}</option>
                    <option value="admin">{t("v2.admin")}</option>
                  </select>
                  <button
                    className="v2-btn v2-btn-secondary"
                    style={{ padding: "5px 12px", fontSize: 12 }}
                    onClick={() => void onToggleActive(user.id, user.is_active, user.display_name || user.username)}
                    disabled={user.id === currentUser?.id || updateUser.isPending}
                  >
                    {user.is_active ? t("v2.deactivate") : t("v2.activate")}
                  </button>
                  <button
                    className="v2-btn v2-btn-danger"
                    style={{ padding: "5px 12px", fontSize: 12 }}
                    onClick={() => void onDelete(user.id, user.display_name || user.username)}
                    disabled={user.id === currentUser?.id || deleteUser.isPending}
                  >
                    {t("v2.delete")}
                  </button>
                </div>
              ))
            )}
          </div>
        </section>
      </div>
    </div>
  );
}
