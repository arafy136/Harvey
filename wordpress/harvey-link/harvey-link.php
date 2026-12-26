<?php
/**
 * Plugin Name: Harvey Link for Payment Studio
 * Description: Lets Harvey create, check and cancel payment links of The Nova Tek Payments. Harvey never sees the Stripe keys and cannot charge a card or refund.
 * Version: 1.0.0
 * Author: The Nova Tek
 * Requires at least: 6.0
 * Requires PHP: 7.4
 */

if ( ! defined( 'ABSPATH' ) ) {
	exit;
}

/* Only the hash of the key is stored here, so nobody can read the key back from the website. */
const HVL_OPTION = 'harvey_link_key_hash';

function hvl_ready() {
	return function_exists( 'tntp_create_request' ) && function_exists( 'tntp_stripe' ) && function_exists( 'tntp_get' ) && function_exists( 'tntp_sync_status' );
}

add_action(
	'rest_api_init',
	function () {
		register_rest_route(
			'harvey-link/v1',
			'/run',
			array(
				'methods'             => 'POST',
				'permission_callback' => 'hvl_allowed',
				'callback'            => 'hvl_run',
			)
		);
	}
);

function hvl_allowed( WP_REST_Request $req ) {
	$hash = (string) get_option( HVL_OPTION, '' );
	$ip   = isset( $_SERVER['REMOTE_ADDR'] ) ? md5( (string) $_SERVER['REMOTE_ADDR'] ) : '0'; // phpcs:ignore
	$bad  = (int) get_transient( 'hvl_bad_' . $ip );
	$key  = (string) $req->get_header( 'x_harvey_key' );
	if ( $bad < 20 && '' !== $hash && '' !== $key && hash_equals( $hash, hash( 'sha256', $key ) ) ) {
		return true;
	}
	set_transient( 'hvl_bad_' . $ip, $bad + 1, 15 * MINUTE_IN_SECONDS );
	return new WP_Error( 'hvl_key', 'This key is not accepted.', array( 'status' => 401 ) );
}

/** The payment request Harvey made under this reference, or 0. Requests made by hand are never found here. */
function hvl_find( $ref ) {
	if ( ! preg_match( '/^[a-f0-9]{32}$/', (string) $ref ) ) {
		return 0;
	}
	$ids = get_posts(
		array(
			'post_type'      => 'tntp_payment',
			'post_status'    => 'any',
			'meta_key'       => '_tntp_harvey_ref', // phpcs:ignore
			'meta_value'     => $ref, // phpcs:ignore
			'posts_per_page' => 1,
			'fields'         => 'ids',
			'no_found_rows'  => true,
		)
	);
	return $ids ? (int) $ids[0] : 0;
}

/** Ask Stripe how it stands, so a payment counts even when no webhook is set up. */
function hvl_fresh( $id ) {
	$r = tntp_get( $id );
	if ( $r['pi'] && in_array( $r['status'], array( 'pending', 'processing' ), true ) ) {
		$pi = tntp_stripe( $r['mode'], 'GET', 'payment_intents/' . rawurlencode( $r['pi'] ) );
		if ( is_wp_error( $pi ) ) {
			return $pi;
		}
		tntp_sync_status( $id, $pi );
		$r = tntp_get( $id );
	}
	return $r;
}

function hvl_view( $r ) {
	return array(
		'url'      => $r['url'],
		'amount'   => $r['amount'],
		'currency' => $r['currency'],
		'mode'     => $r['mode'],
		'status'   => $r['status'],
		'paid_at'  => (int) $r['paid_at'],
	);
}

function hvl_run( WP_REST_Request $req ) {
	nocache_headers();
	if ( ! hvl_ready() ) {
		return array( 'error' => 'The Nova Tek Payments plugin is not active.' );
	}
	$d      = (array) $req->get_json_params();
	$action = isset( $d['action'] ) ? $d['action'] : '';

	if ( 'hello' === $action ) {
		return array( 'site' => get_bloginfo( 'name' ), 'mode' => tntp_mode(), 'ready' => (bool) ( tntp_keys()['sk'] && tntp_keys()['pk'] ), 'currencies' => array_keys( tntp_currencies() ) );
	}

	if ( 'create' === $action ) {
		$ref = isset( $d['ref'] ) ? (string) $d['ref'] : '';
		if ( ! preg_match( '/^[a-f0-9]{32}$/', $ref ) ) {
			return array( 'error' => 'The reference is not valid.' );
		}
		$id = hvl_find( $ref );                                 // the same question twice gives the same link
		if ( ! $id ) {
			$id = tntp_create_request( $d );
			if ( is_wp_error( $id ) ) {
				return array( 'error' => $id->get_error_message() );
			}
			update_post_meta( $id, '_tntp_harvey_ref', $ref );
			wp_update_post( array( 'ID' => $id, 'post_excerpt' => 'Created by Harvey' ) );
		}
		return hvl_view( tntp_get( $id ) );
	}

	if ( 'status' === $action ) {
		$out = array();
		foreach ( array_slice( isset( $d['refs'] ) && is_array( $d['refs'] ) ? $d['refs'] : array(), 0, 20 ) as $ref ) {
			$id = hvl_find( $ref );
			$r  = $id ? hvl_fresh( $id ) : null;
			$out[ (string) $ref ] = ! $id ? array( 'status' => 'missing' ) : ( is_wp_error( $r ) ? array( 'status' => 'unknown' ) : hvl_view( $r ) );
		}
		return array( 'links' => (object) $out );
	}

	if ( 'cancel' === $action ) {
		$id = hvl_find( isset( $d['ref'] ) ? $d['ref'] : '' );
		if ( ! $id ) {
			return array( 'status' => 'missing' );
		}
		$r = hvl_fresh( $id );
		if ( is_wp_error( $r ) ) {
			return array( 'error' => $r->get_error_message() );
		}
		if ( 'pending' === $r['status'] ) {
			$res = tntp_stripe( $r['mode'], 'POST', 'payment_intents/' . rawurlencode( $r['pi'] ) . '/cancel' );
			if ( is_wp_error( $res ) ) {
				return array( 'error' => $res->get_error_message() );
			}
			update_post_meta( $id, '_tntp_status', 'canceled' );
			$r = tntp_get( $id );
		}
		return hvl_view( $r );
	}
	return array( 'error' => 'Harvey asked for something this plugin does not do.' );
}

/* ------------------------------------------------------------------------- the page under Payments */

add_action(
	'admin_menu',
	function () {
		if ( hvl_ready() ) {
			add_submenu_page( 'tntp-payments', 'Harvey', 'Harvey', 'manage_options', 'harvey-link', 'hvl_page' );
		}
	},
	20
);

add_action(
	'admin_post_hvl_key',
	function () {
		if ( ! current_user_can( 'manage_options' ) || ! check_admin_referer( 'hvl_key' ) ) {
			wp_die( 'Not allowed.' );
		}
		if ( isset( $_POST['remove'] ) ) {
			delete_option( HVL_OPTION );
		} else {
			$key = bin2hex( random_bytes( 32 ) );
			update_option( HVL_OPTION, hash( 'sha256', $key ), false );
			set_transient( 'hvl_show_' . get_current_user_id(), $key, 2 * MINUTE_IN_SECONDS );
		}
		wp_safe_redirect( admin_url( 'admin.php?page=harvey-link' ) );
		exit;
	}
);

function hvl_page() {
	$show = get_transient( 'hvl_show_' . get_current_user_id() );
	delete_transient( 'hvl_show_' . get_current_user_id() );
	$on = (bool) get_option( HVL_OPTION );
	?>
	<div class="wrap">
		<h1>Harvey</h1>
		<p>Harvey can create payment links here, see if they are paid, and cancel the ones it made. It cannot see your Stripe keys, charge a card or refund.</p>
		<?php if ( $show ) : ?>
			<div class="notice notice-success"><p><strong>Copy this connection code now. It is shown only once.</strong> Paste it in Harvey, on the Invoices page, under Card payments.</p>
			<p><input type="text" readonly class="large-text code" onclick="this.select()" value="<?php echo esc_attr( rest_url( 'harvey-link/v1/run' ) . '#' . $show ); ?>"></p></div>
		<?php endif; ?>
		<p>Status: <strong><?php echo $on ? 'A code exists' : 'Not connected'; ?></strong></p>
		<form method="post" action="<?php echo esc_url( admin_url( 'admin-post.php' ) ); ?>">
			<input type="hidden" name="action" value="hvl_key">
			<?php wp_nonce_field( 'hvl_key' ); ?>
			<button class="button button-primary"><?php echo $on ? 'Create a new code (the old one stops working)' : 'Create connection code'; ?></button>
			<?php if ( $on ) : ?><button class="button" name="remove" value="1">Disconnect Harvey</button><?php endif; ?>
		</form>
	</div>
	<?php
}
