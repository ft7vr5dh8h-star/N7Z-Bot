
import 'dotenv/config';

import {
  Client,
  GatewayIntentBits,
  REST,
  Routes,
  SlashCommandBuilder,
  PermissionFlagsBits,
  ChannelType,
  ActionRowBuilder,
  ButtonBuilder,
  ButtonStyle,
  EmbedBuilder,
  Events
} from 'discord.js';

import Database from 'better-sqlite3';

const TOKEN = process.env.TOKEN;
const CLIENT_ID = process.env.CLIENT_ID;
const GUILD_ID = process.env.GUILD_ID;

if (!TOKEN || !CLIENT_ID) {
  throw new Error('يرجى وضع TOKEN و CLIENT_ID في ملف .env');
}

// قاعدة البيانات
const db = new Database('n7z-data.sqlite');

db.pragma('journal_mode = WAL');

db.exec(`
CREATE TABLE IF NOT EXISTS warnings (
  id INTEGER PRIMARY KEY AUTOINCREMENT,
  guild_id TEXT,
  user_id TEXT,
  reason TEXT,
  moderator_id TEXT,
  created_at INTEGER
);

CREATE TABLE IF NOT EXISTS subscribers (
  guild_id TEXT,
  user_id TEXT,
  PRIMARY KEY (guild_id, user_id)
);

CREATE TABLE IF NOT EXISTS tickets (
  channel_id TEXT PRIMARY KEY,
  user_id TEXT,
  guild_id TEXT
);
`);

// البوت
const client = new Client({
  intents: [
    GatewayIntentBits.Guilds,
    GatewayIntentBits.GuildMembers,
    GatewayIntentBits.GuildMessages,
    GatewayIntentBits.MessageContent
  ]
});

// أوامر البوت
const commands = [

  new SlashCommandBuilder()
    .setName('ping')
    .setDescription('معرفة سرعة البوت'),

  new SlashCommandBuilder()
    .setName('warn')
    .setDescription('إعطاء تحذير لعضو')
    .addUserOption(o =>
      o.setName('member')
        .setDescription('العضو')
        .setRequired(true))
    .addStringOption(o =>
      o.setName('reason')
        .setDescription('سبب التحذير')
        .setRequired(true))
    .setDefaultMemberPermissions(PermissionFlagsBits.ModerateMembers),

  new SlashCommandBuilder()
    .setName('warnings')
    .setDescription('عرض تحذيرات عضو')
    .addUserOption(o =>
      o.setName('member')
        .setDescription('العضو')
        .setRequired(true))
    .setDefaultMemberPermissions(PermissionFlagsBits.ModerateMembers),

  new SlashCommandBuilder()
    .setName('ban')
    .setDescription('حظر عضو')
    .addUserOption(o =>
      o.setName('member')
        .setDescription('العضو')
        .setRequired(true))
    .addStringOption(o =>
      o.setName('reason')
        .setDescription('السبب')
        .setRequired(false))
    .setDefaultMemberPermissions(PermissionFlagsBits.BanMembers),

  new SlashCommandBuilder()
    .setName('kick')
    .setDescription('طرد عضو')
    .addUserOption(o =>
      o.setName('member')
        .setDescription('العضو')
        .setRequired(true))
    .addStringOption(o =>
      o.setName('reason')
        .setDescription('السبب')
        .setRequired(false))
    .setDefaultMemberPermissions(PermissionFlagsBits.KickMembers),

  new SlashCommandBuilder()
    .setName('timeout')
    .setDescription('إسكات عضو')
    .addUserOption(o =>
      o.setName('member')
        .setDescription('العضو')
        .setRequired(true))
    .addIntegerOption(o =>
      o.setName('minutes')
        .setDescription('المدة بالدقائق')
        .setRequired(true)
        .setMinValue(1)
        .setMaxValue(40320))
    .addStringOption(o =>
      o.setName('reason')
        .setDescription('السبب')
        .setRequired(false))
    .setDefaultMemberPermissions(PermissionFlagsBits.ModerateMembers),

  new SlashCommandBuilder()
    .setName('ticket-panel')
    .setDescription('إنشاء لوحة التذاكر')
    .setDefaultMemberPermissions(PermissionFlagsBits.ManageChannels),

  new SlashCommandBuilder()
    .setName('broadcast-optin')
    .setDescription('الاشتراك أو إلغاء الاشتراك في البث الخاص')
    .addStringOption(o =>
      o.setName('action')
        .setDescription('العملية')
        .setRequired(true)
        .addChoices(
          { name: 'اشتراك', value: 'join' },
          { name: 'إلغاء الاشتراك', value: 'leave' }
        )),

  new SlashCommandBuilder()
    .setName('broadcast')
    .setDescription('إرسال بث خاص للمشتركين')
    .addStringOption(o =>
      o.setName('message')
        .setDescription('نص الرسالة')
        .setRequired(true))
    .setDefaultMemberPermissions(PermissionFlagsBits.Administrator),

  new SlashCommandBuilder()
    .setName('security')
    .setDescription('حالة نظام الحماية')
    .setDefaultMemberPermissions(PermissionFlagsBits.ManageGuild)

].map(command => command.toJSON());

// تسجيل الأوامر
async function registerCommands() {
  const rest = new REST({ version: '10' }).setToken(TOKEN);

  const route = GUILD_ID
    ? Routes.applicationGuildCommands(CLIENT_ID, GUILD_ID)
    : Routes.applicationCommands(CLIENT_ID);

  await rest.put(route, { body: commands });

  console.log('تم تسجيل أوامر N7Z BOT');
}

// مكافحة السبام
const spamUsers = new Map();

client.on(Events.MessageCreate, async message => {
  if (!message.guild || message.author.bot) return;

  const key = `${message.guild.id}:${message.author.id}`;
  const now = Date.now();

  const data = spamUsers.get(key) || [];

  const recent = data.filter(time => now - time < 5000);
  recent.push(now);

  spamUsers.set(key, recent);

  if (recent.length >= 6) {
    spamUsers.delete(key);

    const member = message.member;

    if (
      member &&
      member.moderatable &&
      !member.permissions.has(PermissionFlagsBits.ManageMessages)
    ) {
      try {
        await member.timeout(
          60 * 1000,
          'N7Z Anti-Spam'
        );

        await message.channel.send({
          content: `تم إسكات ${member} لمدة دقيقة بسبب السبام.`
        });
      } catch (error) {
        console.error('خطأ الحماية:', error);
      }
    }
  }
});

// الأوامر والتفاعلات
client.on(Events.InteractionCreate, async interaction => {

  try {

    // أزرار التذاكر
    if (interaction.isButton()) {

      if (interaction.customId === 'n7z_open_ticket') {

        const existing = db.prepare(
          'SELECT channel_id FROM tickets WHERE user_id = ? AND guild_id = ?'
        ).get(interaction.user.id, interaction.guild.id);

        if (existing) {
          return interaction.reply({
            content: 'لديك تذكرة مفتوحة بالفعل.',
            ephemeral: true
          });
        }

        const channel = await interaction.guild.channels.create({
          name: `ticket-${interaction.user.username}`.toLowerCase(),
          type: ChannelType.GuildText,
          permissionOverwrites: [
            {
              id: interaction.guild.id,
              deny: [PermissionFlagsBits.ViewChannel]
            },
            {
              id: interaction.user.id,
              allow: [
                PermissionFlagsBits.ViewChannel,
                PermissionFlagsBits.SendMessages,
                PermissionFlagsBits.ReadMessageHistory
              ]
            },
            {
              id: client.user.id,
              allow: [
                PermissionFlagsBits.ViewChannel,
                PermissionFlagsBits.SendMessages,
                PermissionFlagsBits.ManageChannels
              ]
            }
          ]
        });

        db.prepare(
          'INSERT INTO tickets (channel_id, user_id, guild_id) VALUES (?, ?, ?)'
        ).run(channel.id, interaction.user.id, interaction.guild.id);

        const closeRow = new ActionRowBuilder().addComponents(
          new ButtonBuilder()
            .setCustomId('n7z_close_ticket')
            .setLabel('إغلاق التذكرة')
            .setStyle(ButtonStyle.Danger)
        );

        await channel.send({
          content: `${interaction.user} أهلاً بك في تذكرة الدعم.`,
          components: [closeRow]
        });

        return interaction.reply({
          content: `تم فتح تذكرتك: ${channel}`,
          ephemeral: true
        });
      }

      if (interaction.customId === 'n7z_close_ticket') {

        const ticket = db.prepare(
          'SELECT * FROM tickets WHERE channel_id = ?'
        ).get(interaction.channel.id);

        if (!ticket) {
          return interaction.reply({
            content: 'هذه ليست تذكرة مسجلة.',
            ephemeral: true
          });
        }

        const isOwner = ticket.user_id === interaction.user.id;

        const canManage = interaction.memberPermissions?.has(
          PermissionFlagsBits.ManageChannels
        );

        if (!isOwner && !canManage) {
          return interaction.reply({
            content: 'لا تملك صلاحية إغلاق هذه التذكرة.',
            ephemeral: true
          });
        }

        await interaction.reply('سيتم إغلاق التذكرة.');

        db.prepare(
          'DELETE FROM tickets WHERE channel_id = ?'
        ).run(interaction.channel.id);

        setTimeout(async () => {
          await interaction.channel.delete().catch(console.error);
        }, 3000);

        return;
      }
    }

    if (!interaction.isChatInputCommand()) return;

    const { commandName } = interaction;

    // Ping
    if (commandName === 'ping') {
      return interaction.reply({
        content: `سرعة البوت: ${client.ws.ping}ms`,
        ephemeral: true
      });
    }

    // Warn
    if (commandName === 'warn') {

      const user = interaction.options.getUser('member');
      const reason = interaction.options.getString('reason');

      db.prepare(`
        INSERT INTO warnings
        (guild_id, user_id, reason, moderator_id, created_at)
        VALUES (?, ?, ?, ?, ?)
      `).run(
        interaction.guild.id,
        user.id,
        reason,
        interaction.user.id,
        Date.now()
      );

      return interaction.reply({
        embeds: [
          new EmbedBuilder()
            .setColor(0xffaa00)
            .setTitle('N7Z | تحذير جديد')
            .addFields(
              { name: 'العضو', value: `${user}` },
              { name: 'السبب', value: reason },
              { name: 'المشرف', value: `${interaction.user}` }
            )
            .setTimestamp()
        ]
      });
    }

    // Warnings
    if (commandName === 'warnings') {

      const user = interaction.options.getUser('member');

      const rows = db.prepare(`
        SELECT reason, moderator_id
        FROM warnings
        WHERE guild_id = ? AND user_id = ?
        ORDER BY id DESC
        LIMIT 10
      `).all(interaction.guild.id, user.id);

      const description = rows.length
        ? rows.map((w, i) =>
            `**${i + 1}.** ${w.reason} — <@${w.moderator_id}>`
          ).join('\n')
        : 'لا توجد تحذيرات لهذا العضو.';

      return interaction.reply({
        embeds: [
          new EmbedBuilder()
            .setColor(0xffaa00)
            .setTitle(`تحذيرات ${user.username}`)
            .setDescription(description)
        ],
        ephemeral: true
      });
    }

    // Ban / Kick
    if (commandName === 'ban' || commandName === 'kick') {

      const user = interaction.options.getUser('member');
      const reason = interaction.options.getString('reason') || 'بدون سبب';

      if (user.id === interaction.user.id) {
        return interaction.reply({
          content: 'لا يمكنك معاقبة نفسك.',
          ephemeral: true
        });
      }

      const member = await interaction.guild.members.fetch(user.id)
        .catch(() => null);

      if (!member) {
        return interaction.reply({
          content: 'العضو غير موجود في السيرفر.',
          ephemeral: true
        });
      }

      if (commandName === 'ban') {

        if (!member.bannable) {
          return interaction.reply({
            content: 'لا أستطيع حظر هذا العضو. تحقق من ترتيب الرتب وصلاحيات البوت.',
            ephemeral: true
          });
        }

        await member.ban({ reason });

      } else {

        if (!member.kickable) {
          return interaction.reply({
            content: 'لا أستطيع طرد هذا العضو. تحقق من ترتيب الرتب وصلاحيات البوت.',
            ephemeral: true
          });
        }

        await member.kick(reason);
      }

      return interaction.reply({
        content: `تم تنفيذ ${commandName === 'ban' ? 'الحظر' : 'الطرد'} على ${user}.\nالسبب: ${reason}`
      });
    }

    // Timeout
    if (commandName === 'timeout') {

      const user = interaction.options.getUser('member');
      const minutes = interaction.options.getInteger('minutes');
      const reason = interaction.options.getString('reason') || 'بدون سبب';

      const member = await interaction.guild.members.fetch(user.id)
        .catch(() => null);

      if (!member || !member.moderatable) {
        return interaction.reply({
          content: 'لا أستطيع إسكات هذا العضو.',
          ephemeral: true
        });
      }

      await member.timeout(minutes * 60 * 1000, reason);

      return interaction.reply({
        content: `تم إسكات ${user} لمدة ${minutes} دقيقة.`
      });
    }

    // Ticket panel
    if (commandName === 'ticket-panel') {

      const row = new ActionRowBuilder().addComponents(
        new ButtonBuilder()
          .setCustomId('n7z_open_ticket')
          .setLabel('فتح تذكرة')
          .setEmoji('🎫')
          .setStyle(ButtonStyle.Primary)
      );

      const embed = new EmbedBuilder()
        .setColor(0x5865f2)
        .setTitle('N7Z | الدعم الفني')
        .setDescription('اضغط على الزر بالأسفل لفتح تذكرة مع فريق الإدارة.');

      await interaction.channel.send({
        embeds: [embed],
        components: [row]
      });

      return interaction.reply({
        content: 'تم إنشاء لوحة التذاكر.',
        ephemeral: true
      });
    }

    // Broadcast opt-in
    if (commandName === 'broadcast-optin') {

      const action = interaction.options.getString('action');

      if (action === 'join') {

        db.prepare(`
          INSERT OR IGNORE INTO subscribers (guild_id, user_id)
          VALUES (?, ?)
        `).run(interaction.guild.id, interaction.user.id);

        return interaction.reply({
          content: 'تم اشتراكك في رسائل البث الخاص.',
          ephemeral: true
        });
      }

      db.prepare(`
        DELETE FROM subscribers
        WHERE guild_id = ? AND user_id = ?
      `).run(interaction.guild.id, interaction.user.id);

      return interaction.reply({
        content: 'تم إلغاء اشتراكك في البث.',
        ephemeral: true
      });
    }

    // Broadcast with preview and confirmation
    if (commandName === 'broadcast') {

      const message = interaction.options.getString('message');

      if (message.length > 1800) {
        return interaction.reply({
          content: 'الرسالة طويلة جداً. الحد 1800 حرف.',
          ephemeral: true
        });
      }

      const row = new ActionRowBuilder().addComponents(
        new ButtonBuilder()
          .setCustomId('n7z_broadcast_confirm')
          .setLabel('تأكيد الإرسال')
          .setStyle(ButtonStyle.Success),
        new ButtonBuilder()
          .setCustomId('n7z_broadcast_cancel')
          .setLabel('إلغاء')
          .setStyle(ButtonStyle.Danger)
      );

      pendingBroadcasts.set(interaction.user.id, {
        guildId: interaction.guild.id,
        message,
        expires: Date.now() + 120000
      });

      return interaction.reply({
        content: `**معاينة البث:**\n${message}\n\nسيتم الإرسال للمشتركين فقط. التأكيد متاح لمدة دقيقتين.`,
        components: [row],
        ephemeral: true
      });
    }

    // Security
    if (commandName === 'security') {

      return interaction.reply({
        embeds: [
          new EmbedBuilder()
            .setColor(0x00aa88)
            .setTitle('N7Z | نظام الحماية')
            .addFields(
              { name: 'مكافحة السبام', value: 'مفعّلة' },
              { name: 'قاعدة البيانات', value: 'SQLite' },
              { name: 'مراقبة الرسائل', value: 'مفعّلة' }
            )
        ],
        ephemeral: true
      });
    }

  } catch (error) {

    console.error(error);

    const reply = {
      content: 'حدث خطأ أثناء تنفيذ الأمر. تحقق من صلاحيات البوت.',
      ephemeral: true
    };

    if (interaction.replied || interaction.deferred) {
      await interaction.followUp(reply).catch(console.error);
    } else {
      await interaction.reply(reply).catch(console.error);
    }
  }
});

// تأكيد وإلغاء البث
const pendingBroadcasts = new Map();

client.on(Events.InteractionCreate, async interaction => {

  if (!interaction.isButton()) return;

  if (
    interaction.customId !== 'n7z_broadcast_confirm' &&
    interaction.customId !== 'n7z_broadcast_cancel'
  ) return;

  const pending = pendingBroadcasts.get(interaction.user.id);

  if (
    !pending ||
    pending.guildId !== interaction.guildId ||
    pending.expires < Date.now()
  ) {
    pendingBroadcasts.delete(interaction.user.id);

    return interaction.reply({
      content: 'انتهت صلاحية طلب البث. أنشئ طلباً جديداً.',
      ephemeral: true
    });
  }

  if (interaction.customId === 'n7z_broadcast_cancel') {
    pendingBroadcasts.delete(interaction.user.id);

    return interaction.update({
      content: 'تم إلغاء البث.',
      components: []
    });
  }

  pendingBroadcasts.delete(interaction.user.id);

  await interaction.update({
    content: 'بدأ إرسال البث للمشتركين...',
    components: []
  });

  const subscribers = db.prepare(`
    SELECT user_id FROM subscribers WHERE guild_id = ?
  `).all(pending.guildId);

  let sent = 0;
  let failed = 0;

  for (const subscriber of subscribers) {

    try {
      const user = await client.users.fetch(subscriber.user_id);

      await user.send({
        content: pending.message,
        allowedMentions: { parse: [] }
      });

      sent++;

    } catch {
      failed++;
    }

    // تأخير لتخفيف ضغط الإرسال
    await new Promise(resolve => setTimeout(resolve, 1500));
  }

  await interaction.followUp({
    content: `انتهى البث.\nتم الإرسال: ${sent}\nتعذر الإرسال: ${failed}`,
    ephemeral: true
  });
});

// تشغيل البوت
client.once(Events.ClientReady, async () => {

  console.log(`N7Z BOT ONLINE: ${client.user.tag}`);

  try {
    await registerCommands();
  } catch (error) {
    console.error('تعذر تسجيل الأوامر:', error);
  }
});

client.login(TOKEN);
