frappe.pages["whatsapp-chat"].on_page_load = function (wrapper) {
	const page = frappe.ui.make_app_page({
		parent: wrapper,
		title: __("WhatsApp Chat"),
		single_column: true,
	});

	const $wrapper = $(wrapper);
	$wrapper.addClass("whatsapp-chat-page");
	$wrapper.find(".page-head").hide();
	$wrapper.find(".page-body, .page-content").addClass("whatsapp-chat-page-content full-width");
	$wrapper.find(".layout-main-section-wrapper").addClass("whatsapp-chat-layout-wrapper");
	$wrapper.find(".layout-main-section").addClass("whatsapp-chat-layout-main").empty();

	const css_href = "/assets/whatsapp_ai_agent/css/whatsapp_chat.css?v=3";
	const $css = $('link[href*="whatsapp_chat.css"]');
	if ($css.length) {
		$css.attr("href", css_href);
	} else {
		$("<link>", {
			rel: "stylesheet",
			type: "text/css",
			href: css_href,
		}).appendTo("head");
	}

	window.whatsapp_chat = new WhatsAppChatUI(page.main, $wrapper);
	window.whatsapp_chat.init();
};

frappe.pages["whatsapp-chat"].on_page_show = function () {
	if (window.whatsapp_chat) {
		window.whatsapp_chat.fit_viewport();
		window.whatsapp_chat.refresh_conversations();
	}
};

class WhatsAppChatUI {
	constructor($parent, $page_wrapper) {
		this.$parent = $($parent);
		this.$page_wrapper = $($page_wrapper || $parent);
		this.conversations = [];
		this.active_conversation = null;
		this.messages = [];
		this._realtime_bound = false;
		this._on_resize = () => this.fit_viewport();
	}

	init() {
		this.render_shell();
		this.bind_events();
		this.bind_realtime();
		this.fit_viewport();
		$(window).on("resize.whatsapp_chat", this._on_resize);
		this.refresh_conversations();
	}

	fit_viewport() {
		const $app = this.$parent.find(".wa-chat-app");
		if (!$app.length) return;

		const top = Math.max(0, Math.floor(this.$page_wrapper.offset()?.top || $app.offset()?.top || 0));
		const available = Math.max(320, window.innerHeight - top);
		$app.css({ height: `${available}px`, maxHeight: `${available}px` });
	}

	render_shell() {
		this.$parent.html(`
			<div class="wa-chat-app">
				<aside class="wa-sidebar">
					<div class="wa-sidebar-header">
						<div class="wa-brand">
							<span class="wa-brand-mark"></span>
							<span class="wa-brand-title">${__("WhatsApp")}</span>
						</div>
						<button class="btn btn-default btn-xs wa-refresh-btn" title="${__("Refresh")}">
							${frappe.utils.icon("refresh", "xs")}
						</button>
					</div>
					<div class="wa-conversation-list"></div>
				</aside>
				<section class="wa-main">
					<div class="wa-empty-state">
						<div class="wa-empty-card">
							<h2>${__("WhatsApp AI Agent")}</h2>
							<p>${__("Select a conversation to view messages, toggle AI/Human mode, and reply.")}</p>
						</div>
					</div>
					<div class="wa-chat-panel" style="display:none;">
						<header class="wa-chat-header">
							<div class="wa-chat-peer">
								<div class="wa-avatar"></div>
								<div class="wa-peer-meta">
									<div class="wa-peer-name"></div>
									<div class="wa-peer-phone"></div>
								</div>
							</div>
							<div class="wa-chat-actions">
								<div class="wa-mode-toggle">
									<span class="wa-mode-label">${__("Mode")}</span>
									<select class="form-control wa-mode-select">
										<option value="Agent">${__("Agent")}</option>
										<option value="Human">${__("Human")}</option>
									</select>
								</div>
							</div>
						</header>
						<div class="wa-message-stream"></div>
						<footer class="wa-composer">
							<textarea class="form-control wa-composer-input" rows="1"
								placeholder="${__("Type a message...")}"></textarea>
							<button class="btn btn-primary wa-send-btn">${__("Send")}</button>
						</footer>
					</div>
				</section>
			</div>
		`);

		this.$list = this.$parent.find(".wa-conversation-list");
		this.$empty = this.$parent.find(".wa-empty-state");
		this.$panel = this.$parent.find(".wa-chat-panel");
		this.$stream = this.$parent.find(".wa-message-stream");
		this.$peer_name = this.$parent.find(".wa-peer-name");
		this.$peer_phone = this.$parent.find(".wa-peer-phone");
		this.$avatar = this.$parent.find(".wa-avatar");
		this.$mode = this.$parent.find(".wa-mode-select");
		this.$input = this.$parent.find(".wa-composer-input");
	}

	bind_events() {
		this.$parent.on("click", ".wa-refresh-btn", () => this.refresh_conversations());

		this.$parent.on("click", ".wa-conversation-item", (e) => {
			// Use attr(), not data() — jQuery.data() coerces phone IDs to numbers and breaks lookup
			const name = $(e.currentTarget).attr("data-name");
			this.select_conversation(name);
		});

		this.$mode.on("change", () => {
			if (!this.active_conversation) return;
			const mode = this.$mode.val();
			frappe.call({
				method: "whatsapp_ai_agent.api.chat.set_conversation_mode",
				args: { conversation: this.active_conversation, mode },
				callback: (r) => {
					if (r.message) {
						this.update_conversation_local(this.active_conversation, { mode });
						this.render_conversation_list();
						frappe.show_alert({
							message: __("Mode set to {0}", [mode]),
							indicator: "green",
						});
					}
				},
			});
		});

		this.$parent.on("click", ".wa-send-btn", () => this.send_message());
		this.$input.on("keydown", (e) => {
			if (e.key === "Enter" && !e.shiftKey) {
				e.preventDefault();
				this.send_message();
			}
		});
	}

	bind_realtime() {
		if (this._realtime_bound) return;
		this._realtime_bound = true;

		frappe.realtime.on("whatsapp_new_message", (data) => {
			if (!data || !data.conversation) return;

			const existing = this.conversations.find((c) => c.name === data.conversation);
			if (existing) {
				existing.last_message_preview = data.last_message_preview || data.content;
				existing.last_message_time = data.creation;
				existing.unread_count = data.unread_count || 0;
				existing.mode = data.mode || existing.mode;
				if (data.sender_name) existing.sender_name = data.sender_name;
			} else {
				this.conversations.unshift({
					name: data.conversation,
					phone: data.phone || data.conversation,
					sender_name: data.sender_name || data.phone || data.conversation,
					mode: data.mode || "Agent",
					unread_count: data.unread_count || 0,
					last_message_time: data.creation,
					last_message_preview: data.last_message_preview || data.content,
				});
			}

			this.conversations.sort((a, b) => {
				const ta = a.last_message_time || "";
				const tb = b.last_message_time || "";
				return ta < tb ? 1 : ta > tb ? -1 : 0;
			});
			this.render_conversation_list();

			if (this.active_conversation === data.conversation) {
				const already = this.messages.some((m) => m.name === data.name);
				if (!already) {
					this.messages.push({
						name: data.name,
						role: data.role,
						content: data.content,
						sender_type: data.sender_type,
						creation: data.creation,
					});
					this.append_message_bubble(this.messages[this.messages.length - 1]);
					this.scroll_to_bottom();
				}
			}
		});
	}

	refresh_conversations() {
		frappe.call({
			method: "whatsapp_ai_agent.api.chat.get_conversations",
			args: { limit: 100 },
			callback: (r) => {
				this.conversations = r.message || [];
				this.render_conversation_list();
				if (!this.active_conversation && this.conversations.length) {
					this.select_conversation(this.conversations[0].name);
				}
			},
		});
	}

	render_conversation_list() {
		if (!this.conversations.length) {
			this.$list.html(
				`<div class="wa-list-empty">${__("No conversations yet. Incoming WhatsApp messages will appear here.")}</div>`
			);
			return;
		}

		const html = this.conversations
			.map((c) => {
				const active = String(c.name) === String(this.active_conversation || "") ? "active" : "";
				const mode_class = (c.mode || "Agent").toLowerCase();
				const unread =
					c.unread_count > 0
						? `<span class="wa-unread">${c.unread_count}</span>`
						: "";
				const preview = frappe.utils.escape_html(c.last_message_preview || "");
				const title = frappe.utils.escape_html(c.sender_name || c.phone || c.name);
				const time = c.last_message_time
					? frappe.datetime.prettyDate(c.last_message_time)
					: "";
				return `
					<div class="wa-conversation-item ${active}" data-name="${frappe.utils.escape_html(c.name)}">
						<div class="wa-avatar small">${(title || "?").charAt(0).toUpperCase()}</div>
						<div class="wa-conv-body">
							<div class="wa-conv-top">
								<span class="wa-conv-title">${title}</span>
								<span class="wa-conv-time">${time}</span>
							</div>
							<div class="wa-conv-bottom">
								<span class="wa-conv-preview">${preview}</span>
								<span class="wa-mode-badge ${mode_class}">${frappe.utils.escape_html(c.mode || "Agent")}</span>
								${unread}
							</div>
						</div>
					</div>
				`;
			})
			.join("");

		this.$list.html(html);
	}

	select_conversation(name) {
		name = name != null ? String(name) : "";
		if (!name) return;

		this.active_conversation = name;
		const conv = this.conversations.find((c) => String(c.name) === name);
		if (!conv) return;

		this.$empty.hide();
		this.$panel.css("display", "flex");
		this.fit_viewport();
		this.$peer_name.text(conv.sender_name || conv.phone || conv.name);
		this.$peer_phone.text(conv.phone || conv.name);
		this.$avatar.first().text((conv.sender_name || conv.phone || "?").charAt(0).toUpperCase());
		this.$mode.val(conv.mode || "Agent");
		this.render_conversation_list();

		frappe.call({
			method: "whatsapp_ai_agent.api.chat.get_messages",
			args: { conversation: name, limit: 100 },
			callback: (r) => {
				this.messages = r.message || [];
				this.render_messages();
			},
		});

		if ((conv.unread_count || 0) > 0) {
			frappe.call({
				method: "whatsapp_ai_agent.api.chat.mark_conversation_read",
				args: { conversation: name },
				callback: () => {
					this.update_conversation_local(name, { unread_count: 0 });
					this.render_conversation_list();
				},
			});
		}
	}

	render_messages() {
		this.$stream.empty();
		this.messages.forEach((m) => this.append_message_bubble(m));
		this.scroll_to_bottom();
	}

	append_message_bubble(m) {
		const is_user = m.role === "user" || m.sender_type === "User";
		const side = is_user ? "in" : "out";
		const sender_label = m.sender_type || (is_user ? "User" : "AI");
		const time = m.creation ? frappe.datetime.str_to_user(m.creation) : "";
		const $bubble = $(`
			<div class="wa-bubble ${side}" data-name="${frappe.utils.escape_html(m.name || "")}">
				<div class="wa-bubble-meta">${frappe.utils.escape_html(sender_label)}</div>
				<div class="wa-bubble-text"></div>
				<div class="wa-bubble-time">${frappe.utils.escape_html(time)}</div>
			</div>
		`);
		$bubble.find(".wa-bubble-text").text(m.content || "");
		this.$stream.append($bubble);
	}

	scroll_to_bottom() {
		const el = this.$stream.get(0);
		if (el) el.scrollTop = el.scrollHeight;
	}

	send_message() {
		if (!this.active_conversation) return;
		const content = (this.$input.val() || "").trim();
		if (!content) return;

		this.$input.val("").prop("disabled", true);
		this.$parent.find(".wa-send-btn").prop("disabled", true);

		frappe.call({
			method: "whatsapp_ai_agent.api.chat.send_human_message",
			args: { conversation: this.active_conversation, content },
			callback: (r) => {
				this.$input.prop("disabled", false).focus();
				this.$parent.find(".wa-send-btn").prop("disabled", false);
				if (r.message) {
					const already = this.messages.some((m) => m.name === r.message.name);
					if (!already) {
						this.messages.push(r.message);
						this.append_message_bubble(r.message);
						this.scroll_to_bottom();
					}
					this.update_conversation_local(this.active_conversation, {
						last_message_preview: content.slice(0, 140),
						last_message_time: r.message.creation,
						unread_count: 0,
					});
					this.render_conversation_list();
				}
			},
			error: () => {
				this.$input.val(content).prop("disabled", false);
				this.$parent.find(".wa-send-btn").prop("disabled", false);
			},
		});
	}

	update_conversation_local(name, values) {
		const conv = this.conversations.find((c) => c.name === name);
		if (conv) Object.assign(conv, values);
	}
}
