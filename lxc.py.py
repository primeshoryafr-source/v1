import discord
from discord.ext import commands
from discord import app_commands
import asyncio
import json
import os
from datetime import datetime, timezone

# ═══════════════════════════════════════════════════════════════════════════════
# CONFIG
# ═══════════════════════════════════════════════════════════════════════════════
BOT_TOKEN        = "YOUR_BOT_TOKEN_HERE"
MAIN_ADMIN_ID    = 123456789012345678   # 🔴 Your personal Discord user ID (owner)
DEFAULT_OS       = "ubuntu:22.04"
DEFAULT_RAM      = "512MB"
DEFAULT_DISK     = "10GB"
DEFAULT_CPU      = "1"
DB_FILE          = "db.json"
# ──────────────────────────────────────────────────────────────────────────────

intents = discord.Intents.all()
bot = commands.Bot(command_prefix=".", intents=intents, help_command=None)
tree = bot.tree

# ═══════════════════════════════════════════════════════════════════════════════
# DATABASE
# ═══════════════════════════════════════════════════════════════════════════════

def load_db() -> dict:
    if not os.path.exists(DB_FILE):
        return {
            "users": {},
            "admins": [],
            "plans": {
                "paid": {
                    "starter": {"name":"🟢 Starter","ram":"512MB","disk":"10GB","cpu":"1","price":100,"os":DEFAULT_OS,"description":"512MB RAM • 10GB Disk • 1 vCPU"},
                    "basic":   {"name":"🔵 Basic",  "ram":"1GB",  "disk":"20GB","cpu":"2","price":200,"os":DEFAULT_OS,"description":"1GB RAM • 20GB Disk • 2 vCPU"},
                    "pro":     {"name":"🟣 Pro",    "ram":"2GB",  "disk":"40GB","cpu":"4","price":400,"os":DEFAULT_OS,"description":"2GB RAM • 40GB Disk • 4 vCPU"},
                    "elite":   {"name":"🔴 Elite",  "ram":"4GB",  "disk":"80GB","cpu":"8","price":800,"os":DEFAULT_OS,"description":"4GB RAM • 80GB Disk • 8 vCPU"},
                },
                "boost": {
                    "boost": {"name":"💜 Boost","ram":"512MB","disk":"10GB","cpu":"1","boosts":1,"os":DEFAULT_OS,"description":"512MB RAM • 10GB Disk • 1 vCPU — Free for boosters!"},
                },
                "invite": {
                    "invite": {"name":"📨 Invite","ram":"256MB","disk":"5GB","cpu":"1","invites":5,"os":DEFAULT_OS,"description":"256MB RAM • 5GB Disk • 1 vCPU — Free for inviters!"},
                },
            },
            "purge": {
                "active": False,
                "started_at": None,
                "warn_hours": 48,
                "protected_vps": [],
                "protected_users": [],
                "warned": [],
            },
            "maintenance": False,
        }
    with open(DB_FILE, "r") as f:
        db = json.load(f)
    # Migrate older db.json files that lack new keys
    db.setdefault("purge", {
        "active": False, "started_at": None, "warn_hours": 48,
        "protected_vps": [], "protected_users": [], "warned": [],
    })
    db["purge"].setdefault("protected_vps", [])
    db["purge"].setdefault("protected_users", [])
    db["purge"].setdefault("warned", [])
    db.setdefault("maintenance", False)
    return db

def save_db(db: dict):
    with open(DB_FILE, "w") as f:
        json.dump(db, f, indent=2)

def get_user(db: dict, user_id: int) -> dict:
    uid = str(user_id)
    if uid not in db["users"]:
        db["users"][uid] = {"credits": 0, "vps": [], "shared": [], "suspended": False}
    return db["users"][uid]

def get_vps(user_data: dict, vps_id: int) -> dict | None:
    for v in user_data["vps"]:
        if v["id"] == vps_id:
            return v
    return None

def next_vps_id(user_data: dict) -> int:
    return max((v["id"] for v in user_data["vps"]), default=0) + 1

def container_name(user_id: int, vps_id: int) -> str:
    return f"vps-{user_id}-{vps_id}"

# ═══════════════════════════════════════════════════════════════════════════════
# PERMISSION HELPERS
# ═══════════════════════════════════════════════════════════════════════════════

def is_admin_user(ctx: commands.Context) -> bool:
    db = load_db()
    return ctx.author.id == MAIN_ADMIN_ID or str(ctx.author.id) in db.get("admins", [])

def is_main_admin(ctx: commands.Context) -> bool:
    return ctx.author.id == MAIN_ADMIN_ID

def has_admin_role_member(user: discord.Member) -> bool:
    db = load_db()
    return user.id == MAIN_ADMIN_ID or str(user.id) in db.get("admins", [])

# ═══════════════════════════════════════════════════════════════════════════════
# LXC + EMBED HELPERS
# ═══════════════════════════════════════════════════════════════════════════════

async def run_lxc(args: list[str]) -> tuple[int, str, str]:
    proc = await asyncio.create_subprocess_exec(
        "lxc", *args,
        stdout=asyncio.subprocess.PIPE,
        stderr=asyncio.subprocess.PIPE
    )
    stdout, stderr = await proc.communicate()
    return proc.returncode, stdout.decode().strip(), stderr.decode().strip()

def make_embed(title: str, description: str, success: bool = True, color: discord.Color = None) -> discord.Embed:
    if color is None:
        color = discord.Color.green() if success else discord.Color.red()
    embed = discord.Embed(title=title, description=description, color=color)
    embed.set_footer(text="LXC VPS Manager • prefix: .")
    return embed

async def apply_limits(name: str, ram: str, disk: str, cpu: str) -> list[str]:
    errors = []
    rc, _, err = await run_lxc(["config", "set", name, "limits.memory", ram])
    if rc != 0: errors.append(f"RAM: {err}")
    rc, _, err = await run_lxc(["config", "set", name, "limits.cpu", cpu])
    if rc != 0: errors.append(f"CPU: {err}")
    rc, _, err = await run_lxc(["config", "device", "override", name, "root", "size=" + disk])
    if rc != 0:
        rc2, _, err2 = await run_lxc(["config", "device", "add", name, "root", "disk", "path=/", "pool=default", "size=" + disk])
        if rc2 != 0: errors.append(f"Disk: {err2}")
    return errors

async def get_container_status(cname: str) -> str:
    rc, out, _ = await run_lxc(["list", cname, "--format", "csv", "-c", "s"])
    return out.strip().upper() if rc == 0 and out else "UNKNOWN"

# ═══════════════════════════════════════════════════════════════════════════════
# EVENTS
# ═══════════════════════════════════════════════════════════════════════════════

@bot.event
async def on_ready():
    await tree.sync()
    print(f"✅ {bot.user} online | prefix: .")

@bot.check
async def maintenance_check(ctx: commands.Context) -> bool:
    """Block all non-main-admin commands when maintenance mode is on."""
    db = load_db()
    if db.get("maintenance") and ctx.author.id != MAIN_ADMIN_ID:
        await ctx.send(embed=make_embed(
            "🔧 Maintenance Mode",
            "The bot is currently under **maintenance**. Please try again later.",
            success=False
        ))
        return False
    return True

# ═══════════════════════════════════════════════════════════════════════════════
# .help  — paginated (Page 1: user, Page 2: admin)
# ═══════════════════════════════════════════════════════════════════════════════

def build_help_page1() -> discord.Embed:
    embed = discord.Embed(
        title="🖥️ LXC VPS Bot — User Commands",
        description="All commands use the `.` prefix  •  Page **1/3**",
        color=discord.Color.blurple()
    )
    embed.add_field(name="📋 Plans & Credits", value=(
        "`.plans` — View available VPS plans\n"
        "`.freeplans` — View free plans (boost/invite)\n"
        "`.credits` — Check your credits balance\n"
        "`.buywc <plan>` — Buy VPS with credits\n"
    ), inline=False)
    embed.add_field(name="🖥️ VPS Management", value=(
        "`.manage [user]` — Manage your VPS\n"
        "`.shareuser <@user> <vps#>` — Share VPS access\n"
        "`.shareruser <@user> <vps#>` — Revoke shared access\n"
        "`.manageshared <@owner> <vps#>` — Manage a shared VPS\n"
    ), inline=False)
    embed.set_footer(text="LXC VPS Manager • prefix: .  |  ▶ Admin Cmds")
    return embed

def build_help_page2() -> discord.Embed:
    embed = discord.Embed(
        title="🛡️ LXC VPS Bot — Admin Commands",
        description="All commands use the `.` prefix  •  Page **2/2**",
        color=discord.Color.red()
    )
    embed.add_field(name="👤 User & VPS Management", value=(
        "`.deploy @user` — Deploy VPS for a user (interactive)\n"
        "`.create <@user> <ram> <cpu> <storage>` — Create custom VPS\n"
        "`.deletevps @user` — Delete a user's VPS (interactive)\n"
        "`.upgradevps @user <vps#> <ram> <cpu>` — Upgrade VPS resources\n"
        "`.suspendvps @user` — Suspend a user's VPS (interactive)\n"
        "`.unsuspend @user <vps#>` — Unsuspend a VPS\n"
        "`.suspendall [reason]` — Suspend all running VPS\n"
        "`.stopall [reason]` — Stop all VPS\n"
        "`.listall` — List all VPS and users\n"
        "`.userinfo @user` — Get user info\n"
        "`.vpsinfo <vps_id>` — Get VPS info\n"
    ), inline=False)
    embed.add_field(name="📦 Plan Management", value=(
        "`.editplans` — Edit VPS plans (interactive)\n"
        "`.addpaid <n> <price> <ram> <cpu> <storage> [desc]` — Add paid plan\n"
        "`.addboost <n> <boosts> <ram> <cpu> <storage>` — Add boost plan\n"
        "`.addinvite <n> <invites> <ram> <cpu> <storage>` — Add invite plan\n"
        "`.removeplan <type> <name>` — Remove a plan\n"
        "`.plansedit <type> <name> <desc>` — Edit plan description\n"
    ), inline=False)
    embed.add_field(name="💰 Credits", value=(
        "`.adminc @user <amount>` — Add credits\n"
        "`.adminrc @user <amount|all>` — Remove credits\n"
    ), inline=False)
    embed.add_field(name="⚙️ LXC & Admin Control", value=(
        "`.setram <n> <ram>` / `.setdisk <n> <disk>` / `.setcpu <n> <cpu>`\n"
        "`.setlimits <n> <ram> <disk> <cpu>` / `.limits <n>`\n"
        "`.start <n>` / `.stop <n>` / `.restart <n>` / `.delete <n>`\n"
        "`.list` / `.exec <n> <cmd>` / `.info <n>` / `.tmate <n>`\n"
        "`.adminadd @user` — Add admin *(Main Admin only)*\n"
        "`.adminremove @user` — Remove admin *(Main Admin only)*\n"
    ), inline=False)
    embed.set_footer(text="LXC VPS Manager • prefix: .  |  ◀ User  |  ▶ System Cmds")
    return embed

def build_help_page3() -> discord.Embed:
    embed = discord.Embed(
        title="⚙️ LXC VPS Bot — System Commands",
        description="All commands use the `.` prefix  •  Page **3/3**\n🔑 = Main Admin only",
        color=discord.Color.orange()
    )
    embed.add_field(name="🧹 Purge System 🔑", value=(
        "`.purgestart` — Start the purge system\n"
        "`.purgestop` — Stop the purge system\n"
        "`.purgeinfo` — Show purge system status & stats\n"
        "`.dontpurgevps <vps_id|@user>` — Protect VPS or all of user\'s VPS from purge\n"
        "`.dontpurgevpsr <vps_id|@user>` — Remove purge protection\n"
    ), inline=False)
    embed.add_field(name="🔧 Maintenance 🔑", value=(
        "`.maintenance on` — Enable maintenance mode (blocks all non-admin cmds)\n"
        "`.maintenance off` — Disable maintenance mode\n"
    ), inline=False)
    embed.add_field(name="ℹ️ How Purge Works", value=(
        "When purge is **active**, the bot checks all VPS every **hour**.\n"
        "Stopped VPS with no protection get a **DM warning**.\n"
        "If still stopped after the warning window, the VPS is **deleted**.\n"
        "Use `.dontpurgevps` to protect a specific VPS or all of a user\'s VPS."
    ), inline=False)
    embed.set_footer(text="LXC VPS Manager • prefix: .  |  ◀ Admin Commands")
    return embed

class HelpView(discord.ui.View):
    def __init__(self, show_admin: bool = False):
        super().__init__(timeout=120)
        self.page = 1
        self.show_admin = show_admin

    @discord.ui.button(label="◀ Back", style=discord.ButtonStyle.grey)
    async def prev_btn(self, interaction: discord.Interaction, button: discord.ui.Button):
        if self.page <= 1:
            await interaction.response.send_message("You are on the first page.", ephemeral=True)
            return
        self.page -= 1
        page_map = {1: build_help_page1, 2: build_help_page2, 3: build_help_page3}
        await interaction.response.edit_message(embed=page_map[self.page](), view=self)

    @discord.ui.button(label="▶ Next", style=discord.ButtonStyle.blurple)
    async def next_btn(self, interaction: discord.Interaction, button: discord.ui.Button):
        if self.page >= 3:
            await interaction.response.send_message("You are on the last page.", ephemeral=True)
            return
        if not has_admin_role_member(interaction.user):
            await interaction.response.send_message("❌ This page is restricted to admins.", ephemeral=True)
            return
        if self.page == 2:
            db = load_db()
            if interaction.user.id != MAIN_ADMIN_ID:
                await interaction.response.send_message("❌ System page is restricted to Main Admin only.", ephemeral=True)
                return
        self.page += 1
        page_map = {1: build_help_page1, 2: build_help_page2, 3: build_help_page3}
        await interaction.response.edit_message(embed=page_map[self.page](), view=self)

@bot.command(name="help")
async def help_cmd(ctx: commands.Context):
    view = HelpView(show_admin=is_admin_user(ctx))
    await ctx.send(embed=build_help_page1(), view=view)

# ═══════════════════════════════════════════════════════════════════════════════
# .plans / .freeplans
# ═══════════════════════════════════════════════════════════════════════════════

@bot.command(name="plans")
async def plans_cmd(ctx: commands.Context):
    db = load_db()
    paid = db["plans"]["paid"]
    embed = discord.Embed(title="📦 Available VPS Plans", description="Buy with `.buywc <plan>`", color=discord.Color.gold())
    if not paid:
        embed.description = "No paid plans available yet."
    for key, p in paid.items():
        embed.add_field(
            name=f"{p.get('name', key)}  —  `{p['price']}` credits",
            value=f"{p.get('description','')}\n`Plan ID: {key}`",
            inline=False
        )
    embed.set_footer(text="LXC VPS Manager • prefix: .")
    await ctx.send(embed=embed)

@bot.command(name="freeplans")
async def freeplans_cmd(ctx: commands.Context):
    db = load_db()
    embed = discord.Embed(title="🎁 Free VPS Plans", color=discord.Color.purple())
    boost_plans  = db["plans"].get("boost", {})
    invite_plans = db["plans"].get("invite", {})
    for key, p in boost_plans.items():
        embed.add_field(name=f"💜 {p.get('name', key)}", value=f"{p.get('description','')}\n**Requires:** {p.get('boosts',1)} server boost(s)\n`ID: {key}`", inline=False)
    for key, p in invite_plans.items():
        embed.add_field(name=f"📨 {p.get('name', key)}", value=f"{p.get('description','')}\n**Requires:** {p.get('invites',5)} invite(s)\n`ID: {key}`", inline=False)
    if not boost_plans and not invite_plans:
        embed.description = "No free plans available yet."
    embed.set_footer(text="Contact an admin to claim your free plan.")
    await ctx.send(embed=embed)

# ═══════════════════════════════════════════════════════════════════════════════
# CREDITS COMMANDS
# ═══════════════════════════════════════════════════════════════════════════════

@bot.command(name="credits")
async def credits_cmd(ctx: commands.Context, member: discord.Member = None):
    if member and not is_admin_user(ctx):
        await ctx.send(embed=make_embed("❌ No Permission", "Only admins can check others' credits.", success=False)); return
    target = member or ctx.author
    db = load_db()
    bal = get_user(db, target.id)["credits"]
    await ctx.send(embed=discord.Embed(
        title="💰 Credits Balance",
        description=f"**{target.display_name}** has **{bal}** credits.",
        color=discord.Color.gold()
    ).set_footer(text="LXC VPS Manager • prefix: ."))

@bot.command(name="adminc")
async def adminc_cmd(ctx: commands.Context, member: discord.Member, amount: int):
    if not is_admin_user(ctx): await ctx.send(embed=make_embed("❌ No Permission","Admin only.",success=False)); return
    if amount <= 0: await ctx.send(embed=make_embed("❌ Invalid","Amount must be positive.",success=False)); return
    db = load_db()
    ud = get_user(db, member.id)
    ud["credits"] += amount
    save_db(db)
    await ctx.send(embed=make_embed("✅ Credits Added", f"Added **{amount}** credits to {member.mention}.\nNew balance: **{ud['credits']}**", success=True))

@bot.command(name="adminrc")
async def adminrc_cmd(ctx: commands.Context, member: discord.Member, amount: str):
    if not is_admin_user(ctx): await ctx.send(embed=make_embed("❌ No Permission","Admin only.",success=False)); return
    db = load_db()
    ud = get_user(db, member.id)
    if amount.lower() == "all":
        removed = ud["credits"]
        ud["credits"] = 0
    else:
        try: amt = int(amount)
        except ValueError: await ctx.send(embed=make_embed("❌ Invalid","Use a number or 'all'.",success=False)); return
        removed = min(amt, ud["credits"])
        ud["credits"] = max(0, ud["credits"] - amt)
    save_db(db)
    await ctx.send(embed=make_embed("✅ Credits Removed", f"Removed **{removed}** credits from {member.mention}.\nNew balance: **{ud['credits']}**", success=True))

# keep old names as aliases
@bot.command(name="addcredits")
async def addcredits_cmd(ctx, member: discord.Member, amount: int):
    ctx.message.content = f".adminc"
    await adminc_cmd(ctx, member, amount)

@bot.command(name="removecredits")
async def removecredits_cmd(ctx, member: discord.Member, amount: str):
    await adminrc_cmd(ctx, member, amount)

# ═══════════════════════════════════════════════════════════════════════════════
# ADMIN MANAGEMENT
# ═══════════════════════════════════════════════════════════════════════════════

@bot.command(name="adminadd")
async def adminadd_cmd(ctx: commands.Context, member: discord.Member):
    if not is_main_admin(ctx): await ctx.send(embed=make_embed("❌ No Permission","Main Admin only.",success=False)); return
    db = load_db()
    if str(member.id) in db.get("admins", []):
        await ctx.send(embed=make_embed("⚠️ Already Admin", f"{member.mention} is already an admin.", success=False)); return
    db.setdefault("admins", []).append(str(member.id))
    save_db(db)
    await ctx.send(embed=make_embed("✅ Admin Added", f"{member.mention} is now an admin.", success=True))

@bot.command(name="adminremove")
async def adminremove_cmd(ctx: commands.Context, member: discord.Member):
    if not is_main_admin(ctx): await ctx.send(embed=make_embed("❌ No Permission","Main Admin only.",success=False)); return
    db = load_db()
    if str(member.id) not in db.get("admins", []):
        await ctx.send(embed=make_embed("⚠️ Not Admin", f"{member.mention} is not an admin.", success=False)); return
    db["admins"].remove(str(member.id))
    save_db(db)
    await ctx.send(embed=make_embed("✅ Admin Removed", f"{member.mention} is no longer an admin.", success=True))

# ═══════════════════════════════════════════════════════════════════════════════
# .buywc
# ═══════════════════════════════════════════════════════════════════════════════

@bot.command(name="buywc")
async def buywc_cmd(ctx: commands.Context, plan_key: str = None):
    db   = load_db()
    paid = db["plans"]["paid"]
    if not plan_key or plan_key.lower() not in paid:
        keys = ", ".join(f"`{k}`" for k in paid)
        await ctx.send(embed=make_embed("❌ Invalid Plan", f"Available: {keys}\nSee `.plans` for details.", success=False)); return
    plan      = paid[plan_key.lower()]
    user_data = get_user(db, ctx.author.id)
    if user_data["credits"] < plan["price"]:
        short = plan["price"] - user_data["credits"]
        await ctx.send(embed=make_embed("❌ Insufficient Credits",
            f"Need **{plan['price']}** credits, you have **{user_data['credits']}** (short **{short}**).", success=False)); return
    user_data["credits"] -= plan["price"]
    vps_id = next_vps_id(user_data)
    cname  = container_name(ctx.author.id, vps_id)
    vps_entry = {"id": vps_id, "plan": plan_key, "name": cname,
                 "ram": plan["ram"], "disk": plan["disk"], "cpu": plan["cpu"],
                 "os": plan.get("os", DEFAULT_OS), "shared": [], "suspended": False}
    user_data["vps"].append(vps_entry)
    save_db(db)
    msg = await ctx.send(embed=make_embed("⏳ Deploying...", f"Creating your **{plan.get('name', plan_key)}** VPS...", success=True))
    code, out, err = await run_lxc(["launch", plan.get("os", DEFAULT_OS), cname])
    if code != 0:
        user_data["credits"] += plan["price"]
        user_data["vps"] = [v for v in user_data["vps"] if v["id"] != vps_id]
        save_db(db)
        await msg.edit(embed=make_embed("❌ Deploy Failed", f"```{err or out}```\nCredits refunded.", success=False)); return
    await apply_limits(cname, plan["ram"], plan["disk"], plan["cpu"])
    view = TmateView(cname)
    await msg.edit(embed=make_embed("✅ VPS Deployed!",
        f"**Plan:** {plan.get('name', plan_key)}\n**VPS #:** `{vps_id}`\n**Container:** `{cname}`\n"
        f"**RAM:** `{plan['ram']}` | **Disk:** `{plan['disk']}` | **CPU:** `{plan['cpu']}` core(s)\n"
        f"Credits left: **{user_data['credits']}**", success=True), view=view)

# ═══════════════════════════════════════════════════════════════════════════════
# .deploy @user  — admin deploys for a user (interactive modal)
# ═══════════════════════════════════════════════════════════════════════════════

class DeployModal(discord.ui.Modal, title="Deploy VPS for User"):
    ram   = discord.ui.TextInput(label="RAM",   placeholder="e.g. 1GB",  default="512MB")
    disk  = discord.ui.TextInput(label="Disk",  placeholder="e.g. 20GB", default="10GB")
    cpu   = discord.ui.TextInput(label="CPU Cores", placeholder="e.g. 2", default="1")
    os    = discord.ui.TextInput(label="OS Image", placeholder="e.g. ubuntu:22.04", default="ubuntu:22.04")
    plan  = discord.ui.TextInput(label="Plan Label (display name)", placeholder="e.g. Custom", default="Custom")

    def __init__(self, target: discord.Member):
        super().__init__()
        self.target = target

    async def on_submit(self, interaction: discord.Interaction):
        await interaction.response.defer(thinking=True)
        db        = load_db()
        user_data = get_user(db, self.target.id)
        vps_id    = next_vps_id(user_data)
        cname     = container_name(self.target.id, vps_id)
        vps_entry = {
            "id": vps_id, "plan": str(self.plan), "name": cname,
            "ram": str(self.ram), "disk": str(self.disk), "cpu": str(self.cpu),
            "os": str(self.os), "shared": [], "suspended": False
        }
        user_data["vps"].append(vps_entry)
        save_db(db)
        code, out, err = await run_lxc(["launch", str(self.os), cname])
        if code != 0:
            user_data["vps"] = [v for v in user_data["vps"] if v["id"] != vps_id]
            save_db(db)
            await interaction.followup.send(embed=make_embed("❌ Deploy Failed", f"```{err or out}```", success=False))
            return
        await apply_limits(cname, str(self.ram), str(self.disk), str(self.cpu))
        view = TmateView(cname)
        await interaction.followup.send(embed=make_embed("✅ VPS Deployed for User",
            f"**User:** {self.target.mention}\n**VPS #:** `{vps_id}`\n**Container:** `{cname}`\n"
            f"**RAM:** `{self.ram}` | **Disk:** `{self.disk}` | **CPU:** `{self.cpu}`", success=True), view=view)

@bot.command(name="deploy")
async def deploy_cmd(ctx: commands.Context, member: discord.Member = None):
    if not is_admin_user(ctx): await ctx.send(embed=make_embed("❌ No Permission","Admin only.",success=False)); return
    if not member: await ctx.send(embed=make_embed("❌ Usage",".deploy @user",success=False)); return
    # Send a button that opens the modal (modals can only be sent from interactions)
    class DeployBtn(discord.ui.View):
        @discord.ui.button(label="📋 Fill Deploy Form", style=discord.ButtonStyle.blurple)
        async def open_modal(self, interaction: discord.Interaction, button: discord.ui.Button):
            await interaction.response.send_modal(DeployModal(target=member))
    await ctx.send(
        embed=make_embed("🚀 Deploy VPS", f"Click the button to fill in details for **{member.display_name}**'s VPS.", success=True, color=discord.Color.blurple()),
        view=DeployBtn()
    )

# ═══════════════════════════════════════════════════════════════════════════════
# .create <@user> <ram> <cpu> <storage>
# ═══════════════════════════════════════════════════════════════════════════════

@bot.command(name="create")
async def create_cmd(ctx: commands.Context, member: discord.Member, ram: str, cpu: str, storage: str):
    if not is_admin_user(ctx): await ctx.send(embed=make_embed("❌ No Permission","Admin only.",success=False)); return
    db        = load_db()
    user_data = get_user(db, member.id)
    vps_id    = next_vps_id(user_data)
    cname     = container_name(member.id, vps_id)
    vps_entry = {"id": vps_id, "plan": "custom", "name": cname,
                 "ram": ram, "disk": storage, "cpu": cpu,
                 "os": DEFAULT_OS, "shared": [], "suspended": False}
    user_data["vps"].append(vps_entry)
    save_db(db)
    msg = await ctx.send(embed=make_embed("⏳ Creating VPS...", f"Setting up `{cname}` for {member.mention}...", success=True))
    code, out, err = await run_lxc(["launch", DEFAULT_OS, cname])
    if code != 0:
        user_data["vps"] = [v for v in user_data["vps"] if v["id"] != vps_id]
        save_db(db)
        await msg.edit(embed=make_embed("❌ Failed", f"```{err or out}```", success=False)); return
    await apply_limits(cname, ram, storage, cpu)
    view = TmateView(cname)
    await msg.edit(embed=make_embed("✅ VPS Created",
        f"**User:** {member.mention}\n**VPS #:** `{vps_id}`\n**Container:** `{cname}`\n"
        f"**RAM:** `{ram}` | **Disk:** `{storage}` | **CPU:** `{cpu}`", success=True), view=view)

# ═══════════════════════════════════════════════════════════════════════════════
# PLAN MANAGEMENT
# ═══════════════════════════════════════════════════════════════════════════════

@bot.command(name="addpaid")
async def addpaid_cmd(ctx: commands.Context, name: str, price: int, ram: str, cpu: str, storage: str, *, desc: str = ""):
    if not is_admin_user(ctx): await ctx.send(embed=make_embed("❌ No Permission","Admin only.",success=False)); return
    db = load_db()
    db["plans"]["paid"][name.lower()] = {
        "name": name, "price": price, "ram": ram, "cpu": cpu, "disk": storage,
        "os": DEFAULT_OS, "description": desc or f"{ram} RAM • {storage} Disk • {cpu} vCPU"
    }
    save_db(db)
    await ctx.send(embed=make_embed("✅ Paid Plan Added", f"Plan `{name}` added for **{price}** credits.\n{ram} RAM | {storage} Disk | {cpu} CPU", success=True))

@bot.command(name="addboost")
async def addboost_cmd(ctx: commands.Context, name: str, boosts: int, ram: str, cpu: str, storage: str):
    if not is_admin_user(ctx): await ctx.send(embed=make_embed("❌ No Permission","Admin only.",success=False)); return
    db = load_db()
    db["plans"]["boost"][name.lower()] = {
        "name": name, "boosts": boosts, "ram": ram, "cpu": cpu, "disk": storage,
        "os": DEFAULT_OS, "description": f"{ram} RAM • {storage} Disk • {cpu} vCPU — Free with {boosts} boost(s)!"
    }
    save_db(db)
    await ctx.send(embed=make_embed("✅ Boost Plan Added", f"Plan `{name}` added — requires **{boosts}** boost(s).\n{ram} RAM | {storage} Disk | {cpu} CPU", success=True))

@bot.command(name="addinvite")
async def addinvite_cmd(ctx: commands.Context, name: str, invites: int, ram: str, cpu: str, storage: str):
    if not is_admin_user(ctx): await ctx.send(embed=make_embed("❌ No Permission","Admin only.",success=False)); return
    db = load_db()
    db["plans"]["invite"][name.lower()] = {
        "name": name, "invites": invites, "ram": ram, "cpu": cpu, "disk": storage,
        "os": DEFAULT_OS, "description": f"{ram} RAM • {storage} Disk • {cpu} vCPU — Free with {invites} invite(s)!"
    }
    save_db(db)
    await ctx.send(embed=make_embed("✅ Invite Plan Added", f"Plan `{name}` added — requires **{invites}** invite(s).\n{ram} RAM | {storage} Disk | {cpu} CPU", success=True))

@bot.command(name="removeplan")
async def removeplan_cmd(ctx: commands.Context, plan_type: str, name: str):
    if not is_admin_user(ctx): await ctx.send(embed=make_embed("❌ No Permission","Admin only.",success=False)); return
    ptype = plan_type.lower()
    if ptype not in ("paid", "boost", "invite"):
        await ctx.send(embed=make_embed("❌ Invalid Type","Type must be: paid, boost, or invite.",success=False)); return
    db = load_db()
    if name.lower() not in db["plans"][ptype]:
        await ctx.send(embed=make_embed("❌ Not Found",f"Plan `{name}` not found in `{ptype}` plans.",success=False)); return
    del db["plans"][ptype][name.lower()]
    save_db(db)
    await ctx.send(embed=make_embed("✅ Plan Removed",f"Plan `{name}` removed from `{ptype}` plans.",success=True))

@bot.command(name="plansedit")
async def plansedit_cmd(ctx: commands.Context, plan_type: str, name: str, *, desc: str):
    if not is_admin_user(ctx): await ctx.send(embed=make_embed("❌ No Permission","Admin only.",success=False)); return
    ptype = plan_type.lower()
    if ptype not in ("paid", "boost", "invite"):
        await ctx.send(embed=make_embed("❌ Invalid Type","Type must be: paid, boost, or invite.",success=False)); return
    db = load_db()
    if name.lower() not in db["plans"][ptype]:
        await ctx.send(embed=make_embed("❌ Not Found",f"Plan `{name}` not found in `{ptype}` plans.",success=False)); return
    db["plans"][ptype][name.lower()]["description"] = desc
    save_db(db)
    await ctx.send(embed=make_embed("✅ Plan Updated",f"Description of `{name}` updated to:\n{desc}",success=True))

@bot.command(name="editplans")
async def editplans_cmd(ctx: commands.Context):
    if not is_admin_user(ctx): await ctx.send(embed=make_embed("❌ No Permission","Admin only.",success=False)); return
    db = load_db()
    embed = discord.Embed(title="📝 Plan Editor", description="Current plans — use commands below to modify.", color=discord.Color.orange())
    for ptype in ("paid", "boost", "invite"):
        plans_list = db["plans"].get(ptype, {})
        if plans_list:
            lines = "\n".join(f"• `{k}` — {v.get('description','')}" for k, v in plans_list.items())
        else:
            lines = "*(none)*"
        embed.add_field(name=f"{'💳' if ptype=='paid' else '💜' if ptype=='boost' else '📨'} {ptype.capitalize()} Plans", value=lines, inline=False)
    embed.add_field(name="Commands", value=(
        "`.addpaid <n> <price> <ram> <cpu> <storage> [desc]`\n"
        "`.addboost <n> <boosts> <ram> <cpu> <storage>`\n"
        "`.addinvite <n> <invites> <ram> <cpu> <storage>`\n"
        "`.removeplan <type> <name>`\n"
        "`.plansedit <type> <name> <desc>`"
    ), inline=False)
    embed.set_footer(text="LXC VPS Manager • prefix: .")
    await ctx.send(embed=embed)

# ═══════════════════════════════════════════════════════════════════════════════
# .listall
# ═══════════════════════════════════════════════════════════════════════════════

@bot.command(name="listall")
async def listall_cmd(ctx: commands.Context):
    if not is_admin_user(ctx): await ctx.send(embed=make_embed("❌ No Permission","Admin only.",success=False)); return
    db = load_db()
    embed = discord.Embed(title="📋 All Users & VPS", color=discord.Color.blurple())
    if not db["users"]:
        embed.description = "No users in the database."
    for uid, udata in db["users"].items():
        if not udata.get("vps"):
            continue
        lines = []
        for v in udata["vps"]:
            status = await get_container_status(v["name"])
            icon   = "🟢" if status == "RUNNING" else ("🔴" if status != "STOPPED" else "⚫")
            susp   = " 🔒" if v.get("suspended") else ""
            lines.append(f"{icon} VPS #{v['id']} `{v['name']}` — {v['ram']} | {v['disk']} | {v['cpu']}CPU{susp}")
        embed.add_field(name=f"👤 <@{uid}> — {udata.get('credits',0)} credits", value="\n".join(lines) or "No VPS", inline=False)
    embed.set_footer(text="LXC VPS Manager • prefix: .")
    await ctx.send(embed=embed)

# ═══════════════════════════════════════════════════════════════════════════════
# .userinfo @user
# ═══════════════════════════════════════════════════════════════════════════════

@bot.command(name="userinfo")
async def userinfo_cmd(ctx: commands.Context, member: discord.Member):
    if not is_admin_user(ctx): await ctx.send(embed=make_embed("❌ No Permission","Admin only.",success=False)); return
    db        = load_db()
    user_data = get_user(db, member.id)
    db_admins = db.get("admins", [])
    role      = "👑 Main Admin" if member.id == MAIN_ADMIN_ID else ("🛡️ Admin" if str(member.id) in db_admins else "👤 User")
    embed     = discord.Embed(title=f"👤 User Info — {member.display_name}", color=discord.Color.blurple())
    embed.set_thumbnail(url=member.display_avatar.url)
    embed.add_field(name="Discord ID",  value=f"`{member.id}`",            inline=True)
    embed.add_field(name="Role",        value=role,                         inline=True)
    embed.add_field(name="Credits",     value=f"**{user_data['credits']}**",inline=True)
    embed.add_field(name="VPS Count",   value=str(len(user_data["vps"])),   inline=True)
    embed.add_field(name="Shared Access", value=str(len(user_data.get("shared", []))), inline=True)
    vps_lines = []
    for v in user_data["vps"]:
        status = await get_container_status(v["name"])
        icon   = "🟢" if status == "RUNNING" else "🔴"
        susp   = " 🔒 Suspended" if v.get("suspended") else ""
        vps_lines.append(f"{icon} VPS #{v['id']} `{v['name']}` ({v['plan']}){susp}")
    embed.add_field(name="VPS List", value="\n".join(vps_lines) or "None", inline=False)
    embed.set_footer(text="LXC VPS Manager • prefix: .")
    await ctx.send(embed=embed)

# ═══════════════════════════════════════════════════════════════════════════════
# .vpsinfo <vps_id>
# ═══════════════════════════════════════════════════════════════════════════════

@bot.command(name="vpsinfo")
async def vpsinfo_cmd(ctx: commands.Context, vps_id: str):
    if not is_admin_user(ctx): await ctx.send(embed=make_embed("❌ No Permission","Admin only.",success=False)); return
    db = load_db()
    # Search all users
    found_vps = found_uid = None
    for uid, udata in db["users"].items():
        for v in udata.get("vps", []):
            if str(v["id"]) == str(vps_id) or v["name"] == vps_id:
                found_vps = v
                found_uid = uid
                break
    if not found_vps:
        await ctx.send(embed=make_embed("❌ Not Found",f"No VPS with ID/name `{vps_id}` found.",success=False)); return
    status = await get_container_status(found_vps["name"])
    icon   = "🟢" if status == "RUNNING" else "🔴"
    shared = ", ".join(f"<@{u}>" for u in found_vps.get("shared",[])) or "None"
    embed  = discord.Embed(title=f"🖥️ VPS Info — #{found_vps['id']}", color=discord.Color.blurple())
    embed.add_field(name="Container",  value=f"`{found_vps['name']}`",  inline=True)
    embed.add_field(name="Owner",      value=f"<@{found_uid}>",         inline=True)
    embed.add_field(name="Status",     value=f"{icon} `{status}`",      inline=True)
    embed.add_field(name="Plan",       value=f"`{found_vps['plan']}`",  inline=True)
    embed.add_field(name="RAM",        value=f"`{found_vps['ram']}`",   inline=True)
    embed.add_field(name="Disk",       value=f"`{found_vps['disk']}`",  inline=True)
    embed.add_field(name="CPU",        value=f"`{found_vps['cpu']}`",   inline=True)
    embed.add_field(name="Suspended",  value="🔒 Yes" if found_vps.get("suspended") else "✅ No", inline=True)
    embed.add_field(name="Shared With",value=shared,                    inline=False)
    embed.set_footer(text="LXC VPS Manager • prefix: .")
    await ctx.send(embed=embed)

# ═══════════════════════════════════════════════════════════════════════════════
# SUSPEND / UNSUSPEND
# ═══════════════════════════════════════════════════════════════════════════════

class SuspendView(discord.ui.View):
    """Interactive selector to pick which of a user's VPS to suspend."""
    def __init__(self, member: discord.Member, vps_list: list):
        super().__init__(timeout=120)
        self.member   = member
        self.vps_list = vps_list
        options = [discord.SelectOption(label=f"VPS #{v['id']} ({v['name']})", value=str(v["id"])) for v in vps_list]
        options.insert(0, discord.SelectOption(label="🔒 Suspend ALL", value="all"))
        select = discord.ui.Select(placeholder="Select VPS to suspend...", options=options)
        select.callback = self.do_suspend
        self.add_item(select)

    async def do_suspend(self, interaction: discord.Interaction):
        choice = interaction.data["values"][0]
        db     = load_db()
        ud     = get_user(db, self.member.id)
        targets = ud["vps"] if choice == "all" else [v for v in ud["vps"] if str(v["id"]) == choice]
        results = []
        for v in targets:
            rc, _, err = await run_lxc(["stop", v["name"], "--force"])
            v["suspended"] = True
            results.append(f"VPS #{v['id']} `{v['name']}` — {'✅ stopped' if rc==0 else '⚠️ '+err}")
        save_db(db)
        await interaction.response.edit_message(embed=make_embed(
            "🔒 VPS Suspended",
            f"**User:** {self.member.mention}\n" + "\n".join(results),
            success=True
        ), view=None)

@bot.command(name="suspendvps")
async def suspendvps_cmd(ctx: commands.Context, member: discord.Member):
    if not is_admin_user(ctx): await ctx.send(embed=make_embed("❌ No Permission","Admin only.",success=False)); return
    db = load_db()
    ud = get_user(db, member.id)
    if not ud["vps"]:
        await ctx.send(embed=make_embed("❌ No VPS",f"{member.mention} has no VPS.",success=False)); return
    await ctx.send(
        embed=make_embed("🔒 Suspend VPS",f"Select which VPS to suspend for **{member.display_name}**:",success=True,color=discord.Color.orange()),
        view=SuspendView(member, ud["vps"])
    )

@bot.command(name="unsuspend")
async def unsuspend_cmd(ctx: commands.Context, member: discord.Member, vps_id: int):
    if not is_admin_user(ctx): await ctx.send(embed=make_embed("❌ No Permission","Admin only.",success=False)); return
    db   = load_db()
    ud   = get_user(db, member.id)
    vps  = get_vps(ud, vps_id)
    if not vps:
        await ctx.send(embed=make_embed("❌ Not Found",f"{member.mention} has no VPS #{vps_id}.",success=False)); return
    rc, _, err = await run_lxc(["start", vps["name"]])
    vps["suspended"] = False
    save_db(db)
    await ctx.send(embed=make_embed(
        "✅ VPS Unsuspended",
        f"VPS #{vps_id} `{vps['name']}` for {member.mention} has been **unsuspended** and started.",
        success=(rc == 0)
    ))

@bot.command(name="suspendall")
async def suspendall_cmd(ctx: commands.Context, *, reason: str = "No reason provided"):
    if not is_admin_user(ctx): await ctx.send(embed=make_embed("❌ No Permission","Admin only.",success=False)); return
    db      = load_db()
    count   = 0
    errors  = 0
    for uid, ud in db["users"].items():
        for v in ud.get("vps", []):
            rc, _, _ = await run_lxc(["stop", v["name"], "--force"])
            v["suspended"] = True
            if rc == 0: count += 1
            else: errors += 1
    save_db(db)
    await ctx.send(embed=make_embed("🔒 All VPS Suspended",
        f"Suspended **{count}** VPS.\nFailed: **{errors}**\n**Reason:** {reason}", success=True))

@bot.command(name="stopall")
async def stopall_cmd(ctx: commands.Context, *, reason: str = "No reason provided"):
    if not is_admin_user(ctx): await ctx.send(embed=make_embed("❌ No Permission","Admin only.",success=False)); return
    db    = load_db()
    count = errors = 0
    for uid, ud in db["users"].items():
        for v in ud.get("vps", []):
            rc, _, _ = await run_lxc(["stop", v["name"]])
            if rc == 0: count += 1
            else: errors += 1
    save_db(db)
    await ctx.send(embed=make_embed("⏹️ All VPS Stopped",
        f"Stopped **{count}** VPS.\nFailed: **{errors}**\n**Reason:** {reason}", success=True))

# ═══════════════════════════════════════════════════════════════════════════════
# .upgradevps @user <vps#> <ram> <cpu>
# ═══════════════════════════════════════════════════════════════════════════════

@bot.command(name="upgradevps")
async def upgradevps_cmd(ctx: commands.Context, member: discord.Member, vps_id: int, ram: str, cpu: str):
    if not is_admin_user(ctx): await ctx.send(embed=make_embed("❌ No Permission","Admin only.",success=False)); return
    db  = load_db()
    ud  = get_user(db, member.id)
    vps = get_vps(ud, vps_id)
    if not vps:
        await ctx.send(embed=make_embed("❌ Not Found",f"{member.mention} has no VPS #{vps_id}.",success=False)); return
    old_ram, old_cpu = vps["ram"], vps["cpu"]
    vps["ram"] = ram
    vps["cpu"] = cpu
    save_db(db)
    rc_ram, _, err_ram = await run_lxc(["config", "set", vps["name"], "limits.memory", ram])
    rc_cpu, _, err_cpu = await run_lxc(["config", "set", vps["name"], "limits.cpu", cpu])
    errs = []
    if rc_ram != 0: errs.append(f"RAM: {err_ram}")
    if rc_cpu != 0: errs.append(f"CPU: {err_cpu}")
    body = (f"**User:** {member.mention}\n**VPS #{vps_id}:** `{vps['name']}`\n"
            f"RAM: `{old_ram}` → `{ram}`\nCPU: `{old_cpu}` → `{cpu}` core(s)")
    if errs: body += "\n⚠️ " + " | ".join(errs)
    await ctx.send(embed=make_embed("⬆️ VPS Upgraded", body, success=not errs))

# ═══════════════════════════════════════════════════════════════════════════════
# .deletevps @user  — interactive
# ═══════════════════════════════════════════════════════════════════════════════

class DeleteVPSView(discord.ui.View):
    def __init__(self, member: discord.Member, vps_list: list):
        super().__init__(timeout=120)
        self.member   = member
        self.vps_list = vps_list
        options = [discord.SelectOption(label=f"VPS #{v['id']} ({v['name']})", value=str(v["id"])) for v in vps_list]
        options.insert(0, discord.SelectOption(label="🗑️ Delete ALL", value="all"))
        select = discord.ui.Select(placeholder="Select VPS to delete...", options=options)
        select.callback = self.do_delete
        self.add_item(select)

    async def do_delete(self, interaction: discord.Interaction):
        choice = interaction.data["values"][0]
        db     = load_db()
        ud     = get_user(db, self.member.id)
        if choice == "all":
            targets = list(ud["vps"])
        else:
            targets = [v for v in ud["vps"] if str(v["id"]) == choice]
        results = []
        ids_to_remove = set()
        for v in targets:
            await run_lxc(["stop", v["name"], "--force"])
            rc, _, err = await run_lxc(["delete", v["name"]])
            ids_to_remove.add(v["id"])
            results.append(f"VPS #{v['id']} `{v['name']}` — {'✅ deleted' if rc==0 else '⚠️ '+err}")
        ud["vps"] = [v for v in ud["vps"] if v["id"] not in ids_to_remove]
        save_db(db)
        await interaction.response.edit_message(embed=make_embed(
            "🗑️ VPS Deleted",
            f"**User:** {self.member.mention}\n" + "\n".join(results),
            success=True
        ), view=None)

@bot.command(name="deletevps")
async def deletevps_cmd(ctx: commands.Context, member: discord.Member):
    if not is_admin_user(ctx): await ctx.send(embed=make_embed("❌ No Permission","Admin only.",success=False)); return
    db = load_db()
    ud = get_user(db, member.id)
    if not ud["vps"]:
        await ctx.send(embed=make_embed("❌ No VPS",f"{member.mention} has no VPS.",success=False)); return
    await ctx.send(
        embed=make_embed("🗑️ Delete VPS",f"Select which VPS to delete for **{member.display_name}**:",success=True,color=discord.Color.red()),
        view=DeleteVPSView(member, ud["vps"])
    )

# ═══════════════════════════════════════════════════════════════════════════════
# .manage [user]
# ═══════════════════════════════════════════════════════════════════════════════

@bot.command(name="manage")
async def manage_cmd(ctx: commands.Context, member: discord.Member = None):
    if member and not is_admin_user(ctx):
        await ctx.send(embed=make_embed("❌ No Permission","Only admins can manage others' VPS.",success=False)); return
    target = member or ctx.author
    db     = load_db()
    ud     = get_user(db, target.id)
    if not ud["vps"]:
        await ctx.send(embed=make_embed("📭 No VPS",f"**{target.display_name}** has no VPS.\nBuy one with `.buywc <plan>`.",success=False)); return
    embed = discord.Embed(title=f"🖥️ VPS — {target.display_name}", color=discord.Color.blurple())
    for v in ud["vps"]:
        status = await get_container_status(v["name"])
        icon   = "🟢" if status == "RUNNING" else "🔴"
        susp   = " 🔒 **SUSPENDED**" if v.get("suspended") else ""
        shared = ", ".join(f"<@{u}>" for u in v.get("shared",[])) or "None"
        embed.add_field(
            name=f"{icon} VPS #{v['id']} — `{v['name']}`{susp}",
            value=f"**Plan:** `{v['plan']}` | **RAM:** `{v['ram']}` | **Disk:** `{v['disk']}` | **CPU:** `{v['cpu']}`\n**Shared:** {shared}",
            inline=False
        )
    embed.set_footer(text="Use the buttons to control your VPS")
    view = ManageView(ud["vps"], target.id)
    await ctx.send(embed=embed, view=view)

# ═══════════════════════════════════════════════════════════════════════════════
# .shareuser / .shareruser / .manageshared
# ═══════════════════════════════════════════════════════════════════════════════

@bot.command(name="shareuser")
async def shareuser_cmd(ctx: commands.Context, member: discord.Member, vps_id: int):
    db = load_db(); ud = get_user(db, ctx.author.id); vps = get_vps(ud, vps_id)
    if not vps: await ctx.send(embed=make_embed("❌ Not Found",f"You don't have VPS #{vps_id}.",success=False)); return
    if str(member.id) in vps.get("shared",[]): await ctx.send(embed=make_embed("⚠️ Already Shared",f"{member.mention} already has access.",success=False)); return
    vps.setdefault("shared",[]).append(str(member.id))
    td = get_user(db, member.id)
    td.setdefault("shared",[]).append({"owner_id": str(ctx.author.id), "vps_id": vps_id, "name": vps["name"]})
    save_db(db)
    await ctx.send(embed=make_embed("✅ Access Shared",f"{member.mention} can now access **VPS #{vps_id}**.\nThey use: `.manageshared {ctx.author.id} {vps_id}`",success=True))

@bot.command(name="shareruser")
async def shareruser_cmd(ctx: commands.Context, member: discord.Member, vps_id: int):
    db = load_db(); ud = get_user(db, ctx.author.id); vps = get_vps(ud, vps_id)
    if not vps: await ctx.send(embed=make_embed("❌ Not Found",f"You don't have VPS #{vps_id}.",success=False)); return
    if str(member.id) not in vps.get("shared",[]): await ctx.send(embed=make_embed("⚠️ Not Shared",f"{member.mention} doesn't have access.",success=False)); return
    vps["shared"].remove(str(member.id))
    td = get_user(db, member.id)
    td["shared"] = [s for s in td.get("shared",[]) if not (str(s.get("owner_id"))==str(ctx.author.id) and s.get("vps_id")==vps_id)]
    save_db(db)
    await ctx.send(embed=make_embed("✅ Access Revoked",f"{member.mention} no longer has access to **VPS #{vps_id}**.",success=True))

@bot.command(name="manageshared")
async def manageshared_cmd(ctx: commands.Context, owner: discord.Member, vps_id: int):
    db = load_db(); ud = get_user(db, ctx.author.id)
    has_access = any(str(s.get("owner_id"))==str(owner.id) and s.get("vps_id")==vps_id for s in ud.get("shared",[]))
    if not has_access and not is_admin_user(ctx):
        await ctx.send(embed=make_embed("❌ No Access",f"You don't have shared access to VPS #{vps_id} by {owner.mention}.",success=False)); return
    owner_data = get_user(db, owner.id); vps = get_vps(owner_data, vps_id)
    if not vps: await ctx.send(embed=make_embed("❌ Not Found",f"VPS #{vps_id} not found.",success=False)); return
    status = await get_container_status(vps["name"])
    icon   = "🟢" if status == "RUNNING" else "🔴"
    embed  = discord.Embed(title=f"🔗 Shared VPS #{vps_id}",
        description=f"**Owner:** {owner.mention}\n**Container:** `{vps['name']}`\n**Status:** {icon} `{status}`\n**RAM:** `{vps['ram']}` | **Disk:** `{vps['disk']}` | **CPU:** `{vps['cpu']}`",
        color=discord.Color.blurple())
    embed.set_footer(text="Shared access — limited controls")
    await ctx.send(embed=embed, view=SharedManageView(vps["name"]))

# ═══════════════════════════════════════════════════════════════════════════════
# MANAGE VIEW
# ═══════════════════════════════════════════════════════════════════════════════

class ManageView(discord.ui.View):
    def __init__(self, vps_list: list, owner_id: int):
        super().__init__(timeout=300)
        self.vps_list = vps_list
        self.owner_id = owner_id
        self.selected_vps = vps_list[0] if vps_list else None
        if len(vps_list) > 1:
            opts = [discord.SelectOption(label=f"VPS #{v['id']} ({v['plan']})", value=str(v["id"])) for v in vps_list]
            sel = discord.ui.Select(placeholder="Select a VPS...", options=opts)
            sel.callback = self.select_vps
            self.add_item(sel)

    async def select_vps(self, interaction: discord.Interaction):
        vid = int(interaction.data["values"][0])
        self.selected_vps = next((v for v in self.vps_list if v["id"] == vid), None)
        await interaction.response.send_message(f"Selected VPS #{vid}.", ephemeral=True)

    def _ok(self, i): return i.user.id == self.owner_id or has_admin_role_member(i.user)

    @discord.ui.button(label="▶ Start",   style=discord.ButtonStyle.green,  row=1)
    async def start_b(self, i, b):
        if not self._ok(i): await i.response.send_message("❌ No permission.",ephemeral=True); return
        await i.response.defer(thinking=True,ephemeral=True)
        rc,_,err = await run_lxc(["start",self.selected_vps["name"]])
        await i.followup.send(embed=make_embed("▶️ Started" if rc==0 else "❌ Failed", f"VPS #{self.selected_vps['id']} started." if rc==0 else f"```{err}```",success=(rc==0)),ephemeral=True)

    @discord.ui.button(label="⏹ Stop",   style=discord.ButtonStyle.red,    row=1)
    async def stop_b(self, i, b):
        if not self._ok(i): await i.response.send_message("❌ No permission.",ephemeral=True); return
        await i.response.defer(thinking=True,ephemeral=True)
        rc,_,err = await run_lxc(["stop",self.selected_vps["name"]])
        await i.followup.send(embed=make_embed("⏹️ Stopped" if rc==0 else "❌ Failed", f"VPS #{self.selected_vps['id']} stopped." if rc==0 else f"```{err}```",success=(rc==0)),ephemeral=True)

    @discord.ui.button(label="🔄 Restart",style=discord.ButtonStyle.blurple,row=1)
    async def restart_b(self, i, b):
        if not self._ok(i): await i.response.send_message("❌ No permission.",ephemeral=True); return
        await i.response.defer(thinking=True,ephemeral=True)
        rc,_,err = await run_lxc(["restart",self.selected_vps["name"]])
        await i.followup.send(embed=make_embed("🔄 Restarted" if rc==0 else "❌ Failed", f"VPS #{self.selected_vps['id']} restarted." if rc==0 else f"```{err}```",success=(rc==0)),ephemeral=True)

    @discord.ui.button(label="🔗 tmate",  style=discord.ButtonStyle.grey,   row=1)
    async def tmate_b(self, i, b):
        if not self._ok(i): await i.response.send_message("❌ No permission.",ephemeral=True); return
        await i.response.defer(thinking=True,ephemeral=True)
        await _generate_tmate_session(i, self.selected_vps["name"])

# ═══════════════════════════════════════════════════════════════════════════════
# SHARED MANAGE VIEW
# ═══════════════════════════════════════════════════════════════════════════════

class SharedManageView(discord.ui.View):
    def __init__(self, cname: str):
        super().__init__(timeout=300)
        self.cname = cname

    @discord.ui.button(label="▶ Start",  style=discord.ButtonStyle.green)
    async def start_b(self, i, b):
        await i.response.defer(thinking=True,ephemeral=True)
        rc,_,err = await run_lxc(["start",self.cname])
        await i.followup.send(embed=make_embed("▶️ Started" if rc==0 else "❌ Failed", f"`{self.cname}` started." if rc==0 else f"```{err}```",success=(rc==0)),ephemeral=True)

    @discord.ui.button(label="⏹ Stop",  style=discord.ButtonStyle.red)
    async def stop_b(self, i, b):
        await i.response.defer(thinking=True,ephemeral=True)
        rc,_,err = await run_lxc(["stop",self.cname])
        await i.followup.send(embed=make_embed("⏹️ Stopped" if rc==0 else "❌ Failed", f"`{self.cname}` stopped." if rc==0 else f"```{err}```",success=(rc==0)),ephemeral=True)

    @discord.ui.button(label="🔗 tmate", style=discord.ButtonStyle.blurple)
    async def tmate_b(self, i, b):
        await i.response.defer(thinking=True,ephemeral=True)
        await _generate_tmate_session(i, self.cname)

# ═══════════════════════════════════════════════════════════════════════════════
# TMATE
# ═══════════════════════════════════════════════════════════════════════════════

class TmateView(discord.ui.View):
    def __init__(self, container_name: str):
        super().__init__(timeout=300)
        self.container_name = container_name

    @discord.ui.button(label="🔗 Generate tmate Session", style=discord.ButtonStyle.blurple)
    async def gen_tmate(self, i, b):
        await i.response.defer(thinking=True,ephemeral=True)
        await _generate_tmate_session(i, self.container_name)

    @discord.ui.button(label="⏹ Stop tmate", style=discord.ButtonStyle.red)
    async def stop_tmate(self, i, b):
        await i.response.defer(thinking=True,ephemeral=True)
        rc,_,_ = await run_lxc(["exec",self.container_name,"--","pkill","tmate"])
        await i.followup.send(embed=make_embed("⏹️ tmate Stopped" if rc==0 else "⚠️ Not Running",
            f"tmate killed in `{self.container_name}`." if rc==0 else "No active tmate.",success=(rc==0)),ephemeral=True)

async def _generate_tmate_session(interaction: discord.Interaction, name: str):
    send = interaction.followup.send
    rc,_,_ = await run_lxc(["exec",name,"--","which","tmate"])
    if rc != 0:
        await send(embed=make_embed("⏳ Installing tmate...",f"Installing in `{name}`...",success=True),ephemeral=True)
        rc2,_,err2 = await run_lxc(["exec",name,"--","bash","-c","apt-get update -qq && apt-get install -y tmate"])
        if rc2 != 0:
            await send(embed=make_embed("❌ Install Failed",f"```{err2}```",success=False),ephemeral=True); return
    await run_lxc(["exec",name,"--","pkill","tmate"])
    await asyncio.sleep(1)
    await run_lxc(["exec",name,"--","bash","-c",
        "tmate -S /tmp/tmate.sock new-session -d && "
        "tmate -S /tmp/tmate.sock wait tmate-ready && "
        "tmate -S /tmp/tmate.sock display -p "
        "'#{tmate_ssh} #{tmate_ssh_ro} #{tmate_web} #{tmate_web_ro}' > /tmp/tmate_urls.txt 2>&1"])
    await asyncio.sleep(3)
    rc,urls_out,_ = await run_lxc(["exec",name,"--","cat","/tmp/tmate_urls.txt"])
    if rc != 0 or not urls_out.strip():
        await send(embed=make_embed("❌ tmate Failed","Could not get URLs. Ensure internet access.",success=False),ephemeral=True); return
    parts  = urls_out.strip().split()
    ssh_rw = parts[0] if len(parts)>0 else "N/A"
    ssh_ro = parts[1] if len(parts)>1 else "N/A"
    web_rw = parts[2] if len(parts)>2 else "N/A"
    web_ro = parts[3] if len(parts)>3 else "N/A"
    embed = discord.Embed(title=f"🔗 tmate: `{name}`",color=discord.Color.blurple())
    embed.add_field(name="🖥️ SSH (R/W)",value=f"`{ssh_rw}`",inline=False)
    embed.add_field(name="👁️ SSH (R/O)",value=f"`{ssh_ro}`",inline=False)
    embed.add_field(name="🌐 Web (R/W)",value=f"[Open]({web_rw})" if web_rw!="N/A" else "N/A",inline=True)
    embed.add_field(name="🌐 Web (R/O)",value=f"[Open]({web_ro})" if web_ro!="N/A" else "N/A",inline=True)
    embed.set_footer(text="⚠️ Do NOT share the R/W link publicly!")
    await send(embed=embed,ephemeral=True)

@bot.command(name="tmate")
async def tmate_cmd(ctx: commands.Context, name: str):
    if not is_admin_user(ctx): await ctx.send(embed=make_embed("❌ No Permission","Admin only.",success=False)); return
    rc,_,_ = await run_lxc(["exec",name,"--","which","tmate"])
    if rc != 0:
        await ctx.send(embed=make_embed("⏳ Installing...","Installing tmate...",success=True))
        rc2,_,err2 = await run_lxc(["exec",name,"--","bash","-c","apt-get update -qq && apt-get install -y tmate"])
        if rc2 != 0: await ctx.send(embed=make_embed("❌ Failed",f"```{err2}```",success=False)); return
    await run_lxc(["exec",name,"--","pkill","tmate"])
    await asyncio.sleep(1)
    await run_lxc(["exec",name,"--","bash","-c",
        "tmate -S /tmp/tmate.sock new-session -d && tmate -S /tmp/tmate.sock wait tmate-ready && "
        "tmate -S /tmp/tmate.sock display -p '#{tmate_ssh} #{tmate_ssh_ro} #{tmate_web} #{tmate_web_ro}' > /tmp/tmate_urls.txt 2>&1"])
    await asyncio.sleep(3)
    rc,urls_out,_ = await run_lxc(["exec",name,"--","cat","/tmp/tmate_urls.txt"])
    if rc != 0 or not urls_out.strip(): await ctx.send(embed=make_embed("❌ Failed","Could not get URLs.",success=False)); return
    parts  = urls_out.strip().split()
    ssh_rw = parts[0] if len(parts)>0 else "N/A"
    ssh_ro = parts[1] if len(parts)>1 else "N/A"
    web_rw = parts[2] if len(parts)>2 else "N/A"
    web_ro = parts[3] if len(parts)>3 else "N/A"
    embed = discord.Embed(title=f"🔗 tmate: `{name}`",color=discord.Color.blurple())
    embed.add_field(name="🖥️ SSH (R/W)",value=f"`{ssh_rw}`",inline=False)
    embed.add_field(name="👁️ SSH (R/O)",value=f"`{ssh_ro}`",inline=False)
    embed.add_field(name="🌐 Web (R/W)",value=f"[Open]({web_rw})" if web_rw!="N/A" else "N/A",inline=True)
    embed.add_field(name="🌐 Web (R/O)",value=f"[Open]({web_ro})" if web_ro!="N/A" else "N/A",inline=True)
    embed.set_footer(text="⚠️ Do NOT share the R/W link publicly!")
    await ctx.send(embed=embed,view=TmateView(name))

# ═══════════════════════════════════════════════════════════════════════════════
# ADMIN LXC COMMANDS
# ═══════════════════════════════════════════════════════════════════════════════

BLOCKED = ["rm -rf /","mkfs",":(){:|:&};:","dd if="]

@bot.command(name="delete")
async def delete_cmd(ctx, name: str):
    if not is_admin_user(ctx): await ctx.send(embed=make_embed("❌ No Permission","Admin only.",success=False)); return
    await run_lxc(["stop",name,"--force"])
    rc,_,err = await run_lxc(["delete",name])
    await ctx.send(embed=make_embed("🗑️ Deleted" if rc==0 else "❌ Failed", f"Container `{name}` deleted." if rc==0 else f"```{err}```",success=(rc==0)))

@bot.command(name="start")
async def start_cmd(ctx, name: str):
    if not is_admin_user(ctx): await ctx.send(embed=make_embed("❌ No Permission","Admin only.",success=False)); return
    rc,_,err = await run_lxc(["start",name])
    await ctx.send(embed=make_embed("▶️ Started" if rc==0 else "❌ Failed", f"Container `{name}` started." if rc==0 else f"```{err}```",success=(rc==0)))

@bot.command(name="stop")
async def stop_cmd(ctx, name: str):
    if not is_admin_user(ctx): await ctx.send(embed=make_embed("❌ No Permission","Admin only.",success=False)); return
    rc,_,err = await run_lxc(["stop",name])
    await ctx.send(embed=make_embed("⏹️ Stopped" if rc==0 else "❌ Failed", f"Container `{name}` stopped." if rc==0 else f"```{err}```",success=(rc==0)))

@bot.command(name="restart")
async def restart_cmd(ctx, name: str):
    if not is_admin_user(ctx): await ctx.send(embed=make_embed("❌ No Permission","Admin only.",success=False)); return
    rc,_,err = await run_lxc(["restart",name])
    await ctx.send(embed=make_embed("🔄 Restarted" if rc==0 else "❌ Failed", f"Container `{name}` restarted." if rc==0 else f"```{err}```",success=(rc==0)))

@bot.command(name="list")
async def list_cmd(ctx):
    if not is_admin_user(ctx): await ctx.send(embed=make_embed("❌ No Permission","Admin only.",success=False)); return
    rc,out,err = await run_lxc(["list","--format","csv","-c","n,s,4,m"])
    if rc != 0: await ctx.send(embed=make_embed("❌ Failed",f"```{err}```",success=False)); return
    lines = out.strip().splitlines()
    if not lines or not out: await ctx.send(embed=make_embed("📋 Container List","No containers found.",success=True)); return
    table = "```\n{:<22} {:<10} {:<16} {}\n{}\n".format("NAME","STATUS","IPv4","MEMORY","─"*60)
    for line in lines:
        p = line.split(",")
        if len(p)>=4:
            icon = "🟢" if p[1].upper()=="RUNNING" else "🔴"
            table += f"{icon} {p[0]:<20} {p[1]:<10} {p[2]:<16} {p[3]}\n"
    table += "```"
    await ctx.send(embed=make_embed("📋 Container List",table,success=True))

@bot.command(name="exec")
async def exec_cmd(ctx, name: str, *, command: str):
    if not is_admin_user(ctx): await ctx.send(embed=make_embed("❌ No Permission","Admin only.",success=False)); return
    for b in BLOCKED:
        if b in command: await ctx.send(embed=make_embed("🚫 Blocked",f"`{command}` is not allowed.",success=False)); return
    rc,out,err = await run_lxc(["exec",name,"--"]+command.split())
    output = (out or err or "(no output)")[:1800]
    await ctx.send(embed=make_embed(f"💻 Exec: `{name}`" if rc==0 else f"❌ Exec Failed: `{name}`",
        f"**Command:** `{command}`\n```\n{output}\n```",success=(rc==0)))

@bot.command(name="info")
async def info_cmd(ctx, name: str):
    if not is_admin_user(ctx): await ctx.send(embed=make_embed("❌ No Permission","Admin only.",success=False)); return
    rc,out,err = await run_lxc(["info",name])
    if rc != 0: await ctx.send(embed=make_embed("❌ Failed",f"```{err}```",success=False)); return
    out = out[:1800]+("\n...(truncated)" if len(out)>1800 else "")
    await ctx.send(embed=make_embed(f"ℹ️ Info: `{name}`",f"```\n{out}\n```",success=True))

@bot.command(name="setram")
async def setram_cmd(ctx, name: str, ram: str):
    if not is_admin_user(ctx): await ctx.send(embed=make_embed("❌ No Permission","Admin only.",success=False)); return
    rc,_,err = await run_lxc(["config","set",name,"limits.memory",ram])
    await ctx.send(embed=make_embed("🧠 RAM Updated" if rc==0 else "❌ Failed",f"RAM → `{ram}` on `{name}`" if rc==0 else f"```{err}```",success=(rc==0)))

@bot.command(name="setdisk")
async def setdisk_cmd(ctx, name: str, disk: str):
    if not is_admin_user(ctx): await ctx.send(embed=make_embed("❌ No Permission","Admin only.",success=False)); return
    rc,_,err = await run_lxc(["config","device","override",name,"root","size="+disk])
    if rc != 0: rc,_,err = await run_lxc(["config","device","add",name,"root","disk","path=/","pool=default","size="+disk])
    await ctx.send(embed=make_embed("💾 Disk Updated" if rc==0 else "❌ Failed",f"Disk → `{disk}` on `{name}`" if rc==0 else f"```{err}```",success=(rc==0)))

@bot.command(name="setcpu")
async def setcpu_cmd(ctx, name: str, cpu: str):
    if not is_admin_user(ctx): await ctx.send(embed=make_embed("❌ No Permission","Admin only.",success=False)); return
    rc,_,err = await run_lxc(["config","set",name,"limits.cpu",cpu])
    await ctx.send(embed=make_embed("⚙️ CPU Updated" if rc==0 else "❌ Failed",f"CPU → `{cpu}` on `{name}`" if rc==0 else f"```{err}```",success=(rc==0)))

@bot.command(name="setlimits")
async def setlimits_cmd(ctx, name: str, ram: str, disk: str, cpu: str):
    if not is_admin_user(ctx): await ctx.send(embed=make_embed("❌ No Permission","Admin only.",success=False)); return
    errs = await apply_limits(name,ram,disk,cpu)
    await ctx.send(embed=make_embed("✅ Limits Updated" if not errs else "⚠️ Partial",
        f"`{name}` → RAM `{ram}` | Disk `{disk}` | CPU `{cpu}`" if not errs else "\n".join(f"- {e}" for e in errs),
        success=not errs))

@bot.command(name="limits")
async def limits_cmd(ctx, name: str):
    if not is_admin_user(ctx): await ctx.send(embed=make_embed("❌ No Permission","Admin only.",success=False)); return
    _,ram_val,_  = await run_lxc(["config","get",name,"limits.memory"])
    _,cpu_val,_  = await run_lxc(["config","get",name,"limits.cpu"])
    _,disk_out,_ = await run_lxc(["config","device","show",name])
    disk_val = "not set"
    for line in disk_out.splitlines():
        if "size:" in line: disk_val = line.split("size:")[-1].strip(); break
    embed = discord.Embed(title=f"📊 Limits: `{name}`",color=discord.Color.blurple())
    embed.add_field(name="🧠 RAM",  value=f"`{ram_val or 'not set'}`",inline=True)
    embed.add_field(name="⚙️ CPU",  value=f"`{cpu_val or 'not set'}`",inline=True)
    embed.add_field(name="💾 Disk", value=f"`{disk_val}`",            inline=True)
    embed.set_footer(text="LXC VPS Manager • prefix: .")
    await ctx.send(embed=embed)

# ═══════════════════════════════════════════════════════════════════════════════
# PURGE SYSTEM
# ═══════════════════════════════════════════════════════════════════════════════

@bot.command(name="purgestart")
async def purgestart_cmd(ctx: commands.Context):
    if not is_main_admin(ctx):
        await ctx.send(embed=make_embed("❌ No Permission", "Main Admin only.", success=False)); return
    db = load_db()
    if db["purge"]["active"]:
        await ctx.send(embed=make_embed("⚠️ Already Active", "Purge system is already running.", success=False)); return
    db["purge"]["active"]     = True
    db["purge"]["started_at"] = datetime.now(timezone.utc).isoformat()
    db["purge"]["warned"]     = []
    save_db(db)
    await ctx.send(embed=make_embed(
        "🧹 Purge System Started",
        f"Purge system is now **active**.\n"
        f"Stopped VPS without protection will receive a warning DM.\n"
        f"Warning window: **{db['purge']['warn_hours']} hours**.\n\n"
        f"Use `.dontpurgevps <vps_id|@user>` to protect VPS.\n"
        f"Use `.purgestop` to stop the purge.",
        success=True, color=discord.Color.orange()
    ))

@bot.command(name="purgestop")
async def purgestop_cmd(ctx: commands.Context):
    if not is_main_admin(ctx):
        await ctx.send(embed=make_embed("❌ No Permission", "Main Admin only.", success=False)); return
    db = load_db()
    if not db["purge"]["active"]:
        await ctx.send(embed=make_embed("⚠️ Not Active", "Purge system is not running.", success=False)); return
    db["purge"]["active"]     = False
    db["purge"]["started_at"] = None
    db["purge"]["warned"]     = []
    save_db(db)
    await ctx.send(embed=make_embed(
        "🛑 Purge System Stopped",
        "Purge system has been **deactivated**. No VPS will be deleted.",
        success=True
    ))

@bot.command(name="purgeinfo")
async def purgeinfo_cmd(ctx: commands.Context):
    if not is_admin_user(ctx):
        await ctx.send(embed=make_embed("❌ No Permission", "Admin only.", success=False)); return
    db    = load_db()
    purge = db["purge"]
    active = purge.get("active", False)
    started = purge.get("started_at") or "N/A"
    prot_vps   = purge.get("protected_vps", [])
    prot_users = purge.get("protected_users", [])
    warned     = purge.get("warned", [])

    embed = discord.Embed(
        title="🧹 Purge System Info",
        color=discord.Color.orange() if active else discord.Color.greyple()
    )
    embed.add_field(name="Status",         value="🟢 **Active**" if active else "🔴 **Inactive**", inline=True)
    embed.add_field(name="Warn Window",    value=f"`{purge.get('warn_hours', 48)}` hours", inline=True)
    embed.add_field(name="Started At",     value=f"`{started[:19].replace('T',' ')}`" if started != "N/A" else "N/A", inline=True)
    embed.add_field(name="Protected VPS",  value="\n".join(f"`{v}`" for v in prot_vps) or "None", inline=False)
    embed.add_field(name="Protected Users",value=" ".join(f"<@{u}>" for u in prot_users) or "None", inline=False)
    embed.add_field(name="Warned Users",   value=" ".join(f"<@{u}>" for u in warned) or "None", inline=False)
    embed.set_footer(text="LXC VPS Manager • prefix: .")
    await ctx.send(embed=embed)

@bot.command(name="dontpurgevps")
async def dontpurgevps_cmd(ctx: commands.Context, target: str):
    if not is_admin_user(ctx):
        await ctx.send(embed=make_embed("❌ No Permission", "Admin only.", success=False)); return
    db    = load_db()
    purge = db["purge"]

    # Check if target is a @mention / member
    member = None
    try:
        # Try to convert to member
        member = await commands.MemberConverter().convert(ctx, target)
    except commands.BadArgument:
        pass

    if member:
        # Protect all VPS of that user
        uid       = str(member.id)
        user_data = get_user(db, member.id)
        protected = []
        if uid not in purge.setdefault("protected_users", []):
            purge["protected_users"].append(uid)
        for v in user_data.get("vps", []):
            if v["name"] not in purge.setdefault("protected_vps", []):
                purge["protected_vps"].append(v["name"])
                protected.append(v["name"])
        save_db(db)
        await ctx.send(embed=make_embed(
            "🛡️ Purge Protection Added",
            f"**User:** {member.mention}\n"
            f"All VPS protected: {', '.join(f'`{n}`' for n in protected) or 'none found'}",
            success=True
        ))
    else:
        # Treat as vps container name / id string
        vps_name = target
        purge.setdefault("protected_vps", [])
        if vps_name in purge["protected_vps"]:
            await ctx.send(embed=make_embed("⚠️ Already Protected", f"`{vps_name}` is already purge-protected.", success=False)); return
        purge["protected_vps"].append(vps_name)
        save_db(db)
        await ctx.send(embed=make_embed(
            "🛡️ Purge Protection Added",
            f"VPS `{vps_name}` is now protected from purge.",
            success=True
        ))

@bot.command(name="dontpurgevpsr")
async def dontpurgevpsr_cmd(ctx: commands.Context, target: str):
    if not is_admin_user(ctx):
        await ctx.send(embed=make_embed("❌ No Permission", "Admin only.", success=False)); return
    db    = load_db()
    purge = db["purge"]

    member = None
    try:
        member = await commands.MemberConverter().convert(ctx, target)
    except commands.BadArgument:
        pass

    if member:
        uid       = str(member.id)
        user_data = get_user(db, member.id)
        removed   = []
        if uid in purge.get("protected_users", []):
            purge["protected_users"].remove(uid)
        for v in user_data.get("vps", []):
            if v["name"] in purge.get("protected_vps", []):
                purge["protected_vps"].remove(v["name"])
                removed.append(v["name"])
        save_db(db)
        await ctx.send(embed=make_embed(
            "🗑️ Purge Protection Removed",
            f"**User:** {member.mention}\n"
            f"Removed protection from: {', '.join(f'`{n}`' for n in removed) or 'none'}",
            success=True
        ))
    else:
        vps_name = target
        if vps_name not in purge.get("protected_vps", []):
            await ctx.send(embed=make_embed("⚠️ Not Protected", f"`{vps_name}` is not currently purge-protected.", success=False)); return
        purge["protected_vps"].remove(vps_name)
        save_db(db)
        await ctx.send(embed=make_embed(
            "🗑️ Purge Protection Removed",
            f"VPS `{vps_name}` is no longer purge-protected.",
            success=True
        ))

# ═══════════════════════════════════════════════════════════════════════════════
# MAINTENANCE
# ═══════════════════════════════════════════════════════════════════════════════

@bot.command(name="maintenance")
async def maintenance_cmd(ctx: commands.Context, mode: str = None):
    if not is_main_admin(ctx):
        await ctx.send(embed=make_embed("❌ No Permission", "Main Admin only.", success=False)); return
    if mode not in ("on", "off"):
        await ctx.send(embed=make_embed("❌ Usage", "`.maintenance on` or `.maintenance off`", success=False)); return
    db = load_db()
    db["maintenance"] = (mode == "on")
    save_db(db)
    if mode == "on":
        await ctx.send(embed=make_embed(
            "🔧 Maintenance Mode ON",
            "Bot is now in **maintenance mode**.\nAll commands are blocked for regular users.\nOnly the Main Admin can use commands.",
            success=True, color=discord.Color.orange()
        ))
    else:
        await ctx.send(embed=make_embed(
            "✅ Maintenance Mode OFF",
            "Bot is back **online**. All users can use commands normally.",
            success=True
        ))

# ═══════════════════════════════════════════════════════════════════════════════
# PURGE BACKGROUND TASK
# ═══════════════════════════════════════════════════════════════════════════════

async def purge_loop():
    """Runs every hour. Warns then deletes unprotected stopped VPS."""
    await bot.wait_until_ready()
    while not bot.is_closed():
        await asyncio.sleep(3600)  # run every hour
        db = load_db()
        if not db["purge"].get("active"):
            continue

        purge        = db["purge"]
        protected_vps  = set(purge.get("protected_vps", []))
        protected_users = set(purge.get("protected_users", []))
        warned         = set(purge.get("warned", []))

        for uid, udata in db["users"].items():
            if uid in protected_users:
                continue
            for v in udata.get("vps", []):
                if v["name"] in protected_vps:
                    continue
                if v.get("suspended"):
                    continue
                # Check if stopped
                status = await get_container_status(v["name"])
                if status not in ("STOPPED", "UNKNOWN"):
                    continue

                if uid not in warned:
                    # Send warning DM
                    try:
                        user = await bot.fetch_user(int(uid))
                        await user.send(embed=discord.Embed(
                            title="⚠️ VPS Purge Warning",
                            description=(
                                f"Your VPS **#{v['id']}** (`{v['name']}`) is **stopped** "
                                f"and will be **permanently deleted** in **{purge.get('warn_hours', 48)} hours** "
                                f"if it remains stopped.\n\n"
                                f"Start your VPS or contact an admin to protect it from purge."
                            ),
                            color=discord.Color.orange()
                        ).set_footer(text="LXC VPS Manager"))
                    except Exception:
                        pass
                    warned.add(uid)
                else:
                    # Already warned — delete the VPS
                    await run_lxc(["delete", v["name"], "--force"])
                    udata["vps"] = [x for x in udata["vps"] if x["id"] != v["id"]]
                    # DM deletion notice
                    try:
                        user = await bot.fetch_user(int(uid))
                        await user.send(embed=discord.Embed(
                            title="🗑️ VPS Purged",
                            description=(
                                f"Your VPS **#{v['id']}** (`{v['name']}`) has been **purged** "
                                f"because it was stopped and unprotected.\n\n"
                                f"Purchase a new VPS with `.buywc <plan>`."
                            ),
                            color=discord.Color.red()
                        ).set_footer(text="LXC VPS Manager"))
                    except Exception:
                        pass
                    if uid in warned:
                        warned.discard(uid)

        db["purge"]["warned"] = list(warned)
        save_db(db)


# ═══════════════════════════════════════════════════════════════════════════════
# RUN
# ═══════════════════════════════════════════════════════════════════════════════

bot.loop.create_task(purge_loop())
bot.run(BOT_TOKEN)
