import { NO_PROJECT_ID } from '@/app/chat/sidebar/projects/workspace-groups'
import { $defaultProfileRoute, clearProfilePick, profilePickedInWindow } from '@/store/default-profile'
import { notifyError } from '@/store/notifications'
import {
  $newChatProfile,
  $newChatRoute,
  type AgentProfileRoute,
  captureNewChatSource,
  ensureGatewayAgent,
  ensureGatewayProfile,
  invalidateNewChatIntent,
  liveNewChatSelection,
  pinLegacyNewChatProfile
} from '@/store/profile'
import { $projectScope, ALL_PROJECTS } from '@/store/project-scope'
import {
  isPeerInstanceWindow,
  isProfilePinnedWindow,
  windowConnectionOverride,
  windowProfileOverride
} from '@/store/windows'

/** Only generic New Session actions consult this preference. Explicit profile,
 * agent, project and existing-session actions keep their captured owner, and
 * once this window has picked an owner (switcher, an agent's New chat,
 * `/profile`) generic New Session follows that pick instead. */
export function defaultNewSessionTarget(): { profile: string; route: AgentProfileRoute | null } | null {
  const project = $projectScope.get()

  if (project !== ALL_PROJECTS && project !== NO_PROJECT_ID) {
    return null
  }

  // The window's own pick outranks both the saved default and a profile
  // window's launch profile: the user chose where this window works now.
  if (profilePickedInWindow()) {
    return null
  }

  // An ordinary New Window inherits its opener only for boot. Reusing that
  // seed here would undo a later device/profile selection. Only an explicit
  // "Open profile in new window" makes the peer's launch route a default.
  const profile = !isPeerInstanceWindow() || isProfilePinnedWindow() ? windowProfileOverride() : null
  // A live explicit selection (a rail pick still settling, or the pin once the
  // gateway adopted it) is the profile this new chat belongs to; the window's
  // saved boot default must not override it, or the chat lands on the default
  // profile right after a profile switch (t_181c2e0c). An explicit window
  // launch route above still wins: a window opened for one profile keeps it.
  const saved = profile
    ? { connectionId: windowConnectionOverride(), profile }
    : liveNewChatSelection()
      ? null
      : $defaultProfileRoute.get()

  if (!saved) {
    return null
  }

  // A captured target can explicitly choose the legacy profile door (null
  // route), distinct from no default and from the override-bypassing `local`.
  return {
    profile: saved.profile,
    route: saved.connectionId === null ? null : { connectionId: saved.connectionId, profile: saved.profile }
  }
}

export function prepareDefaultNewSession(): void {
  // A live explicit selection is the user's selected profile for the next new
  // chat. A generic New Session must neither revoke it (invalidate) nor
  // overwrite it with the window's saved boot default: both discard the
  // selection and the chat lands on the default profile instead (t_181c2e0c).
  if (liveNewChatSelection()) {
    return
  }

  invalidateNewChatIntent()
  const target = defaultNewSessionTarget()

  if (target) {
    // The default wins this new session: a pick still dialing no longer counts.
    clearProfilePick()
    prepareNewSessionFor(target)
  }
}

/** Pin the next new chat to `target` exactly (a null route is the legacy
 *  profile-only door, never the active remote) and bring its backend forward;
 *  `onOpened` runs once that backend opened. */
export function prepareNewSessionFor(
  target: { profile: string; route: AgentProfileRoute | null },
  onOpened?: () => void
): void {
  if (target.route) {
    $newChatProfile.set(target.profile)
    $newChatRoute.set(target.route)
    captureNewChatSource(target.route.connectionId)
  } else {
    pinLegacyNewChatProfile(target.profile)
  }

  const activation = target.route
    ? ensureGatewayAgent(target.route.connectionId, target.profile)
    : ensureGatewayProfile(target.profile, { forceLegacyRoute: true })

  void activation.then(onOpened).catch(error => {
    notifyError(error, `Failed to open profile "${target.profile}"`)
  })
}
